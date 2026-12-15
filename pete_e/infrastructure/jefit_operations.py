"""Owner operations for the read-only integration. Each action uses a retained profile and account."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
import time
from uuid import UUID, uuid4, uuid5

from psycopg.rows import dict_row

from pete_e.domain.auth import AuthenticatedPrincipal, GLOBAL_COMMAND_SCOPE
from pete_e.infrastructure.workout_switch import load_switch
from pete_e.domain.command_target import current_target, date_in_zone
from pete_e.domain.jefit_import import bounds
from pete_e.domain.workout_evidence import HistoryWindow
from pete_e.infrastructure import jefit_https
from pete_e.infrastructure.jefit_readiness import (
    JefitReadiness,
    daily_window,
    history_days,
    TokenProof,
    VerifiedCredentials,
    require,
)

PROOFS = Path("/etc/pete-e/jefit-proofs")
STORE = Path("/var/lib/pete-e/jefit")


def proof_path(pat):
    # The external attestor and runtime independently identify the same PAT.
    return PROOFS / (sha256(pat.encode()).hexdigest() + ".json")


def _trusted(metadata):
    require(metadata.st_uid == 0 and not metadata.st_mode & 0o027)


def verify_token(pat):
    for directory in (PROOFS.parent, PROOFS):
        info = directory.lstat()
        _trusted(info)
        require(stat.S_ISDIR(info.st_mode))
    fd = os.open(proof_path(pat), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(fd)
        _trusted(info)
        require(stat.S_ISREG(info.st_mode) and info.st_size <= 2048)
        record = json.load(handle)
    return TokenProof(
        UUID(record["version"]),
        record["account_id"],
        record["scope"],
        record["elite"],
        datetime.fromisoformat(record["expires_at"]),
    )


@dataclass(frozen=True)
class ReadDecision:
    profile_id: int
    connection_id: UUID
    version: UUID
    zone: str
    first: date | None
    last: date | None
    cap: int | None
    per_minute: int
    fresh_seconds: int
    expires_at: datetime
    overlap_days: int | None = None


class JefitOperations(JefitReadiness):
    def __init__(self, pool):
        # Only this dedicated command can dispatch. Local projections never get a transport.
        super().__init__(pool, STORE, verify=verify_token, transport=self._exchange)

    def authorize_reads(self, principal, decision: ReadDecision):
        require(current_target() is None)
        d = decision
        require(all(type(n) is int and n > 0 for n in (d.per_minute, d.fresh_seconds)))
        if d.overlap_days is not None:
            require(type(d.overlap_days) is int and 1 <= d.overlap_days <= 366)
        if d.first is None and d.last is None and d.cap is None:
            require(d.overlap_days is not None)
            max_days = 366
        else:
            lower, _ = bounds(d.first, d.last, d.zone)
            require(lower >= 0 and type(d.cap) is int and d.cap > 0)
            require(
                d.last < date_in_zone(d.zone)
                if d.overlap_days is None
                else d.last >= date_in_zone(d.zone) - timedelta(days=1)
            )
            max_days = (d.last - d.first).days + 1
        source = self.registry.select(
            "jefit", profile_id=d.profile_id, connection_id=d.connection_id
        )
        require(source.timezone_name == d.zone and not source.connected)
        grant = uuid4()
        with self.registry.lease(source, require_connected=False) as conn:
            owner = self._owner(conn, principal)
            require(
                conn.execute(
                    """SELECT 1 FROM provider_connections c JOIN user_profiles p ON p.id=c.profile_id
                WHERE c.id=%s AND NOT c.connected AND p.timezone=%s
                AND NOT EXISTS (SELECT FROM workout_source_rollbacks WHERE profile_id=p.id)
                AND %s::uuid=(SELECT version FROM jefit_credentials WHERE connection_id=c.id
                             ORDER BY sequence DESC LIMIT 1)""",
                    (source.id, d.zone, d.version),
                ).fetchone()
            )
            creds = VerifiedCredentials(
                self.root, self.verify, source.account_id, d.version
            )
            pat = creds.read(source)["pat"]
            proof = self.verify(pat)
            require(
                proof.version == d.version
                and datetime.now(timezone.utc) < d.expires_at <= proof.expires_at
            )
            conn.execute(
                """INSERT INTO jefit_read_grants
                (id,version,connection_id,profile_id,approved_by,expires_at,per_minute,max_days,fresh_seconds)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    grant,
                    d.version,
                    source.id,
                    d.profile_id,
                    owner,
                    d.expires_at,
                    d.per_minute,
                    max_days,
                    d.fresh_seconds,
                ),
            )
            conn.execute(
                "INSERT INTO jefit_read_limits(grant_id,first_day,last_day,request_cap) VALUES (%s,%s,%s,%s)",
                (grant, d.first, d.last, d.cap),
            )
            if d.overlap_days is not None:
                conn.execute(
                    "INSERT INTO jefit_daily_policies(grant_id,overlap_days,saved_policy) VALUES (%s,%s,1)",
                    (grant, d.overlap_days),
                )
            conn.execute(
                "UPDATE provider_connections SET connected=true WHERE id=%s",
                (source.id,),
            )
        return grant

    def activate_daily(self, principal, profile_id, connection_id, grant_id, first):
        """Pin a source midnight and grant together. Never move an existing boundary."""
        require(current_target() is None)
        source = self.registry.select(
            "jefit", profile_id=profile_id, connection_id=connection_id
        )
        lower, _ = bounds(first, first, source.timezone_name)
        require(lower >= 0)
        boundary = datetime.fromtimestamp(lower, timezone.utc)
        with self.registry.lease(source) as conn, conn.cursor(
            row_factory=dict_row
        ) as cur:
            owner = self._owner(conn, principal)
            grant = cur.execute(
                """SELECT g.* FROM jefit_read_grants g
              JOIN jefit_daily_policies dp ON dp.grant_id=g.id
              JOIN jefit_read_limits l ON l.grant_id=g.id
              JOIN user_profiles p ON p.id=g.profile_id
              WHERE g.id=%s AND g.connection_id=%s AND p.timezone=%s
              AND now() BETWEEN g.approved_at AND g.expires_at
              AND NOT EXISTS (SELECT FROM jefit_read_stops WHERE grant_id=g.id)""",
                (grant_id, source.id, source.timezone_name),
            ).fetchone()
            require(grant and grant["approved_by"] == owner)
            VerifiedCredentials(
                self.root, self.verify, source.account_id, grant["version"]
            ).read(source)
            fence = load_switch(cur, profile_id)
            if not fence:
                require(first <= date_in_zone(source.timezone_name))
                cur.execute(
                    "INSERT INTO workout_source_fences VALUES (%s,%s,%s)",
                    (profile_id, boundary, source.timezone_name),
                )
                fence = load_switch(cur, profile_id)
            require(
                not fence.rolled_back
                and fence.first_day == first
                and fence.source_zone == source.timezone_name
            )
            cur.execute(
                """INSERT INTO jefit_cutover_decisions(grant_id,profile_id,approved_by)
                        VALUES (%s,%s,%s) ON CONFLICT DO NOTHING""",
                (grant_id, profile_id, owner),
            )

            cur.execute(
                "INSERT INTO jefit_continuous(grant_id) VALUES (%s) ON CONFLICT DO NOTHING",
                (grant_id,),
            )

    def import_routine(self, principal, profile_id, connection_id, grant_id, body):
        from psycopg.types.json import Jsonb
        from pete_e.domain.jefit_routine import routine_view

        require(current_target() is None)
        source = self.registry.select(
            "jefit", profile_id=profile_id, connection_id=connection_id
        )
        plan = routine_view(body, source.account_id)
        with self.registry.lease(source) as conn:
            owner = self._owner(conn, principal)
            require(
                conn.execute(
                    """INSERT INTO jefit_routines(grant_id,routine)
                SELECT g.id,%s FROM jefit_read_grants g JOIN jefit_cutover_decisions d ON d.grant_id=g.id
                WHERE g.id=%s AND g.connection_id=%s AND d.approved_by=%s AND g.expires_at>now()
                AND NOT EXISTS (SELECT FROM jefit_read_stops WHERE grant_id=g.id)
                AND NOT EXISTS (SELECT FROM workout_source_rollbacks WHERE profile_id=g.profile_id)
                ON CONFLICT(grant_id) DO UPDATE SET routine=EXCLUDED.routine,synced_at=clock_timestamp()
                RETURNING grant_id""",
                    (Jsonb(plan), grant_id, connection_id, owner),
                ).fetchone()
            )

    def daily(
        self,
        profile_id,
        grant_id,
        *,
        routine=False,
        backfill=False,
        manual=None,
        detailed=False,
    ):
        """Stable identities for daily sessions, routines and each historical slice."""
        require(current_target() is None and isinstance(grant_id, UUID))
        with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            grant = cur.execute(
                """SELECT g.connection_id,g.per_minute,l.first_day,l.last_day,p.overlap_days,c.timezone_name,
                   g.max_days, EXISTS (SELECT FROM jefit_continuous WHERE grant_id=g.id) AS ongoing
                   FROM jefit_read_grants g JOIN jefit_daily_policies p ON p.grant_id=g.id
                   JOIN jefit_read_limits l ON l.grant_id=g.id
                   JOIN provider_connections c ON c.id=g.connection_id AND c.connected
                   WHERE g.id=%s AND g.profile_id=%s AND p.saved_policy=1
                     AND clock_timestamp() BETWEEN g.approved_at AND g.expires_at
                     AND NOT EXISTS (SELECT FROM jefit_read_stops WHERE grant_id=g.id)""",
                (grant_id, profile_id),
            ).fetchone()
            require(grant)
            zone = grant["timezone_name"]
            today = date_in_zone(zone)
            fence = load_switch(cur, profile_id)
            start, end = daily_window(grant, today, fence)
            if manual is not None:
                require(grant["ongoing"] and isinstance(manual, UUID) and not backfill)
            if backfill:
                require(not routine)
                if not grant["ongoing"] or start <= fence.first_day:
                    return None
                # One older slice per hour, only after a successful current read.
                # Fill internal gaps as well as initial history. Never replay the
                # daily request or use a new ID to bypass an uncertain outcome.
                if not cur.execute(
                    """SELECT 1 FROM jefit_daily_reads WHERE grant_id=%s
                    AND run_date=%s AND end_date=%s AND coverage IN ('partial','empty')""",
                    (grant_id, today, end),
                ).fetchone():
                    return None
                covered = cur.execute(
                    """SELECT start_date,end_date FROM jefit_daily_reads
                    WHERE grant_id=%s AND coverage IN ('partial','empty')
                    ORDER BY end_date DESC""",
                    (grant_id,),
                ).fetchall()
                end = start - timedelta(days=1)
                earliest = fence.first_day
                for period in covered:
                    if period["end_date"] < end:
                        earliest = max(earliest, period["end_date"] + timedelta(days=1))
                        break
                    end = min(end, period["start_date"] - timedelta(days=1))
                if end < earliest:
                    return None
                start = max(earliest, end - timedelta(days=history_days(grant) - 1))
                key = uuid5(grant_id, f"history:{end}:{today}")
                if cur.execute(
                    """SELECT 1 FROM profile_command_targets
                    WHERE operation='jefit_capture' AND parameters->>'grant'=%s
                    AND local_date=%s AND (parameters->>'end')::date<local_date-1
                    AND (id=%s OR created_at>=date_trunc('hour',now())) LIMIT 1""",
                    (str(grant_id), today, key),
                ).fetchone():
                    return None
        principal = AuthenticatedPrincipal.for_machine(
            "jefit-daily", auth_scheme="system", scopes=(GLOBAL_COMMAND_SCOPE,)
        )
        suffix = today.isoformat() if manual is None else f"manual:{manual}:{today}"
        if routine:
            target = self.commands.prepare(
                principal=principal,
                profile_id=profile_id,
                expected_zone=zone,
                target_id=uuid5(grant_id, "routine:" + suffix),
                operation="jefit_capture",
                parent_sync_id=manual,
                parameters=dict(
                    start=start.isoformat(),
                    end=end.isoformat(),
                    grant=str(grant_id),
                    per_minute=grant["per_minute"],
                    routine=True,
                ),
            )
            outcome = self._sync_routine(target)
            if detailed:
                return {
                    "agreed": "refreshed",
                    "access": "access denied",
                    "unexpected": "unexpected response",
                    "throttled": "rate limited",
                    "limit": "blocked or rate limited",
                }.get(outcome, "unavailable")
            return outcome == "agreed"
        return self.capture(
            principal,
            profile_id=profile_id,
            connection_id=grant["connection_id"],
            zone=zone,
            grant_id=grant_id,
            request_id=key if backfill else uuid5(grant_id, suffix),
            manual=manual,
            start=start,
            end=end,
            per_minute=grant["per_minute"],
        )

    def _sync_routine(self, target):
        """Separate reservation, same grant cap, rate, deadline and backoff as sessions."""
        from pete_e.infrastructure.jefit_trial_ledger import TrialLedger, delay_seconds
        from pete_e.infrastructure.jefit_connection import _unique_fields
        from pete_e.domain.jefit_routine import routine_view
        from psycopg.types.json import Jsonb

        ledger = TrialLedger(self.pool)
        with self.commands.execution(target.id) as (retained, profile):
            require(retained == target and target.parameters.get("routine") is True)
            source = self.registry.select(
                "jefit",
                profile_id=target.profile_id,
                connection_id=UUID(target.connections["jefit"]),
            )
            with self.registry.lease(source) as conn:
                grant, creds = self._gate(conn, target, source)
                require(grant["switched"] and grant["overlap_days"])
                prior = ledger.prior(target)
                if prior:
                    return prior
                if not ledger.reserve(target, source, 1):
                    return "limit"
                _, creds = self._gate(conn, target, source)
                headers = {"Authorization": "Bearer " + creds.read(source)["pat"]}
                reply = self._authorized_get(
                    target, "/api/v2/user/current-routine", headers
                )
                if reply.status_code == 429:
                    ledger.finish(
                        target,
                        1,
                        "throttled",
                        delay_seconds(reply.headers.get("Retry-After")),
                    )
                    return "throttled"
                outcome = "access" if reply.status_code in (401, 403) else "unexpected"
                if reply.status_code == 200:
                    try:
                        body = json.loads(
                            reply.content, object_pairs_hook=_unique_fields
                        )
                        plan = routine_view(body, source.account_id)
                    except (
                        ValueError,
                        TypeError,
                        KeyError,
                        ArithmeticError,
                        AttributeError,
                        OverflowError,
                        RecursionError,
                    ):
                        outcome = "unexpected"
                    else:
                        self._gate(conn, target, source)
                        conn.execute(
                            """INSERT INTO jefit_routines(grant_id,routine) VALUES (%s,%s)
                            ON CONFLICT(grant_id) DO UPDATE SET routine=EXCLUDED.routine,synced_at=clock_timestamp()""",
                            (grant["id"], Jsonb(plan)),
                        )
                        outcome = "agreed"
                conn.execute(
                    "INSERT INTO jefit_trial_results(target_id,ordinal,blocked_until) VALUES (%s,1,clock_timestamp())",
                    (target.id,),
                )
                conn.execute(
                    "INSERT INTO jefit_trial_receipts(target_id,outcome) VALUES (%s,%s)",
                    (target.id, outcome),
                )
                return outcome

    def status(self, principal, profile_id, connection_id):
        """Show ledger state even after credential loss. No authority to send."""
        require(current_target() is None)
        source = self.registry.select(
            "jefit", profile_id=profile_id, connection_id=connection_id
        )
        with self.registry.lease(
            source, require_connected=False, execution=False
        ) as conn:
            self._owner(conn, principal)
            return conn.execute(
                """SELECT count(*),
              count(*) FILTER (WHERE r.target_id IS NULL),
              count(*) FILTER (WHERE i.target_id IS NULL AND t.operation='jefit_capture' AND NOT (t.parameters ? 'routine')),
              coalesce(bool_or(r.blocked_until>clock_timestamp()),false)
              FROM jefit_trial_attempts a
              JOIN profile_command_targets t ON t.id=a.target_id
              LEFT JOIN jefit_trial_results r USING(target_id,ordinal)
              LEFT JOIN jefit_imports i ON i.target_id=a.target_id
              WHERE a.connection_id=%s""",
                (source.id,),
            ).fetchone()

    def stop(self, principal, profile_id, connection_id):
        require(current_target() is None)
        source = self.registry.select(
            "jefit", profile_id=profile_id, connection_id=connection_id
        )
        with self.registry.lease(
            source, require_connected=False, execution=False
        ) as conn:
            self._owner(conn, principal)
            conn.execute(
                "UPDATE provider_connections SET connected=false WHERE id=%s",
                (source.id,),
            )

    def _exchange(self, request, *, allow_redirects):
        target = current_target()
        require(target and target.operation == "jefit_capture")
        require(not target.parameters.get("routine"))
        path = jefit_https._validate_request(request, allow_redirects)
        start, end = (
            date.fromisoformat(target.parameters[k]) for k in ("start", "end")
        )
        lo, hi = bounds(start, end, target.timezone_name)
        require(path == f"/api/v2/user/sessions?startDate={int(lo)}&endDate={int(hi)}")
        return self._authorized_get(target, path, request.headers)

    def _authorized_get(self, target, path, headers):
        require(target == current_target() and target.operation == "jefit_capture")
        if target.parameters.get("routine"):
            require(path == "/api/v2/user/current-routine")
        else:
            lo, hi = bounds(
                date.fromisoformat(target.parameters["start"]),
                date.fromisoformat(target.parameters["end"]),
                target.timezone_name,
            )
            require(
                path == f"/api/v2/user/sessions?startDate={int(lo)}&endDate={int(hi)}"
            )
        with self.pool.connection() as conn:
            started = time.monotonic()
            pending = conn.execute(
                """SELECT extract(epoch FROM g.expires_at-clock_timestamp()),g.version,c.account_id,g.expires_at
                FROM jefit_trial_attempts a JOIN jefit_read_grants g ON g.connection_id=a.connection_id
                JOIN jefit_read_limits l ON l.grant_id=g.id
                JOIN provider_connections c ON c.id=g.connection_id AND c.connected
                JOIN profile_command_targets t ON t.id=a.target_id AND t.operation='jefit_capture'
                  AND t.parameters->>'grant'=g.id::text
                WHERE a.target_id=%s AND a.ordinal=1 AND a.connection_id=%s AND g.id=%s
                  AND NOT EXISTS (SELECT FROM jefit_trial_results WHERE target_id=a.target_id)
                  AND NOT EXISTS (SELECT FROM jefit_read_stops WHERE grant_id=g.id)""",
                (target.id, target.connections["jefit"], target.parameters["grant"]),
            ).fetchone()
        require(pending and pending[0] > 0)
        header = headers["Authorization"]
        require(header.startswith("Bearer "))
        proof = VerifiedCredentials(self.root, self.verify, pending[2], pending[1])
        deadline = started + min(20, float(pending[0]))

        def authorize_write():
            proof.attest(header[7:])
            require(
                datetime.now(timezone.utc) < pending[3] and time.monotonic() < deadline
            )

        authorize_write()
        return jefit_https._exchange(
            path, headers, deadline, before_send=authorize_write
        )

    def inspect_capture(self, principal, capture):
        """Private owner display. Approval re-reads this revision under the source lease."""
        require(current_target() is None)
        with self.commands.execution(str(capture)) as (target, _):
            require(target.operation == "jefit_capture")
            source = self.registry.select("jefit", profile_id=target.profile_id)
            with self.registry.lease(source) as conn:
                self._owner(conn, principal)
                row = conn.execute(
                    """SELECT digest,coverage,omissions,observed_at FROM jefit_imports
                    WHERE target_id=%s AND connection_id=%s""",
                    (capture, source.id),
                ).fetchone()
                require(row)
                trees = conn.execute(
                    "SELECT facts,omissions FROM jefit_sessions WHERE target_id=%s ORDER BY ordinal",
                    (capture,),
                ).fetchall()
                window = HistoryWindow(
                    source.profile_id,
                    source.timezone_name,
                    date.fromisoformat(target.parameters["start"]),
                    date.fromisoformat(target.parameters["end"]),
                )
                return source, window, row, trees
