"""Leased capture and owner review shared by isolated tests and J06B."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import re
from uuid import UUID, NAMESPACE_URL, uuid5

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from pete_e.domain.command_target import current_target, date_in_zone
from pete_e.domain.jefit_import import bounds
from pete_e.domain.jefit_review import SaveReview, reviewed_history, daily_history
from pete_e.domain.provider_connection import ConnectionUnavailable, ProviderConnection
from pete_e.domain.workout_evidence import ObservedHistory
from pete_e.infrastructure.command_target_repository import CommandTargetRepository
from pete_e.infrastructure.connection_credentials import ConnectionCredentials
from pete_e.infrastructure.connection_repository import PostgresConnectionRepository
from pete_e.infrastructure.jefit_evidence_repository import (
    PostgresJefitEvidenceRepository,
)
from pete_e.infrastructure.jefit_reader import SessionsReader
from pete_e.infrastructure.jefit_https import _validate_request
from pete_e.infrastructure.jefit_trial_ledger import TrialLedger, delay_seconds
from pete_e.infrastructure.workout_switch import load_switch


def history_days(grant):
    # Separate from the edit overlap. Keep each archived response bounded.
    return min(60, grant["max_days"])


def daily_window(grant, today, fence):
    end = today - timedelta(days=1)
    start = today - timedelta(days=min(grant["overlap_days"], grant["max_days"]))
    if grant["ongoing"]:
        require(fence)
    else:
        require(grant["first_day"] and end <= grant["last_day"])
        start = max(start, grant["first_day"])
    if fence:
        require(not fence.rolled_back)
        start = max(start, fence.first_day)
    require(start <= end)
    return start, end


def require(condition):
    if not condition:
        raise ConnectionUnavailable("JEFIT authorization or evidence unavailable")


@dataclass(frozen=True)
class TokenProof:
    version: UUID
    account_id: str
    scope: str
    elite: bool
    expires_at: datetime


class VerifiedCredentials:
    def __init__(self, root, verify, account, version):
        self.version = version
        self.verify = verify
        self.account = account
        self.directory = Path(root) / str(version)

    def attest(self, pat):
        try:
            proof = self.verify(pat)
            require(
                isinstance(proof, TokenProof)
                and isinstance(pat, str)
                and re.fullmatch(r"[a-zA-Z0-9._~+/-]+=*", pat)
                and isinstance(self.version, UUID)
                and proof.version == self.version
                and proof.account_id == self.account
                and proof.scope == "read-only"
                and proof.elite is True
                and proof.expires_at > datetime.now(timezone.utc)
            )
            return self.account, proof.scope
        except Exception:
            raise ConnectionUnavailable("Independent JEFIT proof required") from None

    def read(self, binding):
        try:
            return self._load(binding)
        except OSError:
            raise ConnectionUnavailable("Protected credentials unavailable") from None

    def _load(self, binding):
        require(
            not self.directory.parent.is_symlink()
            and not self.directory.parent.stat().st_mode & 0o077
            and not self.directory.is_symlink()
            and not self.directory.stat().st_mode & 0o077
        )
        require(not (self.directory / f"{binding.id}.json").is_symlink())
        credentials = ConnectionCredentials(self.directory).read(binding)
        self.attest(credentials["pat"])
        return credentials


class SingleRead(SessionsReader):
    retry_once = False


class Reservation:
    """Commit before I/O. Settle normal replies with evidence, throttles independently."""

    def __init__(self, ledger, target, binding, transport):
        self.ledger, self.target, self.binding, self.transport = (
            ledger,
            target,
            binding,
            transport,
        )
        self.received = False

    def reserve(self, account):
        require(account == self.binding.account_id)
        return self.ledger.reserve(self.target, self.binding, 1)

    def send(self, request, *, allow_redirects):
        _validate_request(request, allow_redirects)
        response = self.transport(request, allow_redirects=allow_redirects)
        self.received = (
            type(response.status_code) is int and response.status_code != 429
        )
        return response

    def throttle(self, account, header, retry):
        self.ledger.finish(self.target, 1, None, delay_seconds(header))
        return False


class JefitReadiness:
    def __init__(self, pool, root, *, verify, transport):
        self.pool = pool
        self.commands = CommandTargetRepository(pool)
        self.registry = PostgresConnectionRepository(pool)
        self.root, self.verify, self.transport = Path(root), verify, transport

    @staticmethod
    def _owner(conn, principal):
        require(principal.can_manage_profiles and principal.user is not None)
        uid = principal.user.id
        require(
            conn.execute(
                """SELECT 1 FROM auth_users u JOIN auth_user_roles r ON r.user_id=u.id
            WHERE u.id=%s AND u.is_active AND r.role_name='owner' FOR SHARE""",
                (uid,),
            ).fetchone()
        )
        return str(uid)

    def stage(self, principal, *, profile_id, account, zone, version, pat):
        require(current_target() is None)
        creds = VerifiedCredentials(self.root, self.verify, account, version)
        with self.pool.connection() as conn:
            self._owner(conn, principal)
            require(
                conn.execute(
                    "SELECT 1 FROM user_profiles WHERE id=%s AND is_active AND timezone=%s",
                    (profile_id, zone),
                ).fetchone()
            )
        creds.attest(pat)
        source = self.registry.register(
            ProviderConnection(
                uuid5(NAMESPACE_URL, f"pete-e/jefit//{account}"),
                profile_id,
                "jefit",
                account,
                zone,
                connected=False,
            )
        )
        with self.registry.lease(source, require_connected=False) as conn:
            owner = self._owner(conn, principal)
            require(
                conn.execute(
                    """SELECT 1 FROM provider_connections c JOIN user_profiles p ON p.id=c.profile_id
            WHERE c.id=%s AND NOT c.connected AND p.timezone=%s""",
                    (source.id, zone),
                ).fetchone()
            )
            conn.execute(
                """INSERT INTO jefit_credentials(version,connection_id,profile_id,account_id,staged_by)
                         VALUES(%s,%s,%s,%s,%s)""",
                (version, source.id, profile_id, account, owner),
            )
            self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
            require(not self.root.is_symlink() and not self.root.stat().st_mode & 0o077)
            creds.directory.mkdir(mode=0o700)
            ConnectionCredentials(creds.directory).write(source, {"pat": pat})
            creds.read(source)
        return source

    def _gate(self, conn, target, source, *, report=False):
        require(
            target.operation == "jefit_capture"
            and source.connected
            and target.timezone_name == source.timezone_name
        )
        with conn.cursor(row_factory=dict_row) as cur:
            self.commands.authorize_jefit(cur, target, source)
            fence = load_switch(cur, source.profile_id)
            grant = cur.execute(
                """SELECT g.*, l.first_day, l.last_day, policy.overlap_days, d.approved_at AS switched,
               EXISTS (SELECT FROM jefit_continuous WHERE grant_id=g.id) AS ongoing FROM jefit_read_grants g
               JOIN jefit_read_limits l ON l.grant_id=g.id
               JOIN auth_users u ON u.id::text=g.approved_by AND u.is_active
               JOIN auth_user_roles r ON r.user_id=u.id AND r.role_name='owner'
               JOIN user_profiles p ON p.id=g.profile_id
               LEFT JOIN jefit_daily_policies policy ON policy.grant_id=g.id
               LEFT JOIN jefit_cutover_decisions d ON d.grant_id=g.id
               WHERE g.id=%s AND g.connection_id=%s AND p.timezone=%s
                 AND clock_timestamp() BETWEEN g.approved_at AND g.expires_at
                 AND NOT EXISTS (SELECT FROM jefit_read_stops WHERE grant_id=g.id)
                 AND g.version=(SELECT version FROM jefit_credentials WHERE connection_id=g.connection_id
                                ORDER BY sequence DESC LIMIT 1) FOR SHARE OF u,r""",
                (target.parameters["grant"], source.id, source.timezone_name),
            ).fetchone()
        require(grant and target.parameters["per_minute"] == grant["per_minute"])
        start = date.fromisoformat(target.parameters["start"])
        end = date.fromisoformat(target.parameters["end"])
        if not grant["ongoing"]:
            require(
                grant["first_day"]
                and grant["first_day"] <= start <= end <= grant["last_day"]
            )
        if grant["overlap_days"] is not None:
            expected = daily_window(grant, target.local_date, fence)
            prefix = "routine:" if target.parameters.get("routine") else ""
            if not prefix and end < expected[0]:
                require(
                    grant["ongoing"] and 0 <= (end - start).days < history_days(grant)
                )
                prefix = f"history:{end}:"
            else:
                require(expected == (start, end))
            if "parent_sync_id" in target.actor:
                manual = UUID(target.actor["parent_sync_id"])
                require(grant["ongoing"] and prefix in ("", "routine:"))
                parent = self.commands.get(str(manual))
                require(
                    parent.operation in ("sync", "jefit_sync")
                    and parent.local_date == target.local_date
                    and parent.profile_id == target.profile_id
                    and parent.connections.get("jefit") == str(source.id)
                    and parent.actor.get("workout_phase", "").startswith("jefit:")
                )
                if not report:
                    with conn.cursor(row_factory=dict_row) as cur:
                        self.commands.authorize_jefit(cur, parent, source)
                prefix += f"manual:{manual}:"
            require(
                target.actor.get("machine_client_id") == "jefit-daily"
                and target.actor.get("auth_scheme") == "system"
                and UUID(str(target.id))
                == uuid5(grant["id"], prefix + target.local_date.isoformat())
                and (report or target.local_date == date_in_zone(source.timezone_name))
            )
        if fence:
            require(
                not fence.rolled_back
                and grant["switched"]
                and grant["approved_at"]
                <= grant["switched"]
                <= datetime.now(timezone.utc)
                and target.parameters["start"] >= fence.first_day.isoformat()
            )
        elif report:
            require(False)
        creds = VerifiedCredentials(
            self.root, self.verify, source.account_id, grant["version"]
        )
        creds.read(source)
        return grant, creds

    def capture(
        self,
        principal,
        *,
        profile_id,
        connection_id,
        zone,
        grant_id,
        request_id,
        manual=None,
        start,
        end,
        per_minute,
    ):
        require(
            current_target() is None
            and callable(self.transport)
            and type(per_minute) is int
            and all(
                isinstance(key, UUID) for key in (connection_id, grant_id, request_id)
            )
        )
        lower, upper = bounds(start, end, zone)
        require(lower >= 0)
        target = self.commands.prepare(
            principal=principal,
            profile_id=profile_id,
            expected_zone=zone,
            target_id=request_id,
            operation="jefit_capture",
            parent_sync_id=manual,
            parameters=dict(
                start=start.isoformat(),
                end=end.isoformat(),
                grant=str(grant_id),
                per_minute=per_minute,
            ),
        )
        with self.commands.execution(target.id) as (retained, profile):
            require(
                retained == target
                and end < target.local_date
                and zone == profile["timezone"]
            )
            source = self.registry.select(
                "jefit", profile_id=profile_id, connection_id=connection_id
            )
            with self.registry.lease(source) as conn:
                grant, creds = self._gate(conn, target, source)
                if grant["overlap_days"] is None:
                    require(self._owner(conn, principal) == grant["approved_by"])
                require((end - start).days < grant["max_days"])
                require(
                    not conn.execute(
                        """SELECT 1 FROM jefit_trial_attempts a LEFT JOIN jefit_imports i USING(target_id)
                    WHERE a.target_id=%s AND i.target_id IS NULL""",
                        (target.id,),
                    ).fetchone()
                )

                def send(request, *, allow_redirects):
                    # Reservation may wait on another account operation. Recheck
                    # the live proof and exact envelope after that wait.
                    _, current = self._gate(conn, target, source)
                    pat = current.read(source)["pat"]
                    require(request.headers["Authorization"] == "Bearer " + pat)
                    return self.transport(request, allow_redirects=allow_redirects)

                budget = Reservation(TrialLedger(self.pool), target, source, send)
                reader = SingleRead(
                    transport=budget.send, attest=creds.attest, budget=budget
                )
                repository = PostgresJefitEvidenceRepository(self.registry, creds)
                receipt = repository._ingest_under_lease(
                    conn, target, source, reader, lower, upper
                )
                if budget.received:
                    conn.execute(
                        """INSERT INTO jefit_trial_results(target_id,ordinal,blocked_until)
                    VALUES (%s,1,clock_timestamp())""",
                        (target.id,),
                    )
                self._gate(conn, target, source)
                return receipt

    def _latest(self, conn, source, window, *, history=False):
        with conn.cursor(row_factory=dict_row) as cur:
            row = cur.execute(
                """SELECT i.* FROM jefit_imports i JOIN profile_command_targets t ON t.id=i.target_id
                WHERE i.connection_id=%s AND t.operation='jefit_capture'
                AND (i.end_date=t.local_date-1 OR NOT EXISTS
                     (SELECT FROM jefit_continuous WHERE grant_id::text=t.parameters->>'grant'))
                ORDER BY i.revision DESC LIMIT 1""",
                (source.id,),
            ).fetchone()
            require(row)
            require(
                not cur.execute(
                    """SELECT 1 FROM jefit_trial_attempts a
                 LEFT JOIN jefit_trial_results r USING(target_id,ordinal)
                 JOIN profile_command_targets t ON t.id=a.target_id
                 LEFT JOIN jefit_imports i ON i.target_id=a.target_id
                 WHERE a.connection_id=%s AND (r.target_id IS NULL OR
                     (t.operation='jefit_capture' AND NOT (t.parameters ? 'routine') AND i.target_id IS NULL))""",
                    (source.id,),
                ).fetchone()
            )
        target = self.commands.get(str(row["target_id"]))
        grant, _ = self._gate(conn, target, source, report=True)
        if grant["overlap_days"] is None:
            require(
                (row["start_date"], row["end_date"]) == (window.start, window.cutoff)
            )
        else:
            require(history and row["end_date"] >= window.start)
        require(
            grant["switched"] <= row["observed_at"]
            and target.actor.get("workout_phase", "").startswith("capture:")
        )
        require(
            conn.execute(
                """SELECT clock_timestamp() BETWEEN %s::timestamptz
          AND %s::timestamptz + %s * interval '1 second'""",
                (row["observed_at"], row["observed_at"], grant["fresh_seconds"]),
            ).fetchone()[0]
        )
        return row, grant

    @staticmethod
    def _project(conn, source, window, row, review):
        require(
            all(
                type(value) is int and value > 0
                for pair in review.saved_pairs
                for value in pair
            )
        )
        rows = conn.execute(
            "SELECT facts,omissions FROM jefit_sessions WHERE target_id=%s ORDER BY ordinal",
            (row["target_id"],),
        ).fetchall()
        require(
            len(rows) == row["session_count"]
            and all("set_type" not in issues for _, issues in rows)
        )
        history = reviewed_history(
            source,
            window,
            review,
            row["target_id"],
            row["coverage"],
            row["omissions"],
            rows,
        )
        require(history.evidence)
        return history

    def approve(self, principal, review: SaveReview, *, digest, expires_at):
        require(current_target() is None)
        window = review.window
        with self.commands.execution(str(review.capture)):
            source = self.registry.select(
                "jefit",
                profile_id=window.profile_id,
                connection_id=review.connection_id,
            )
            with self.registry.lease(source) as conn:
                owner = self._owner(conn, principal)
                row, grant = self._latest(conn, source, window)
                require(row["digest"] == digest and expires_at.utcoffset() is not None)
                self._project(conn, source, window, row, review)
                conn.execute(
                    """INSERT INTO jefit_save_reviews
                   (target_id,profile_id,connection_id,account_id,grant_id,digest,saved_pairs,policy,reviewer,expires_at)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,1,%s,%s)""",
                    (
                        review.capture,
                        source.profile_id,
                        source.id,
                        source.account_id,
                        grant["id"],
                        digest,
                        Jsonb(sorted(review.saved_pairs)),
                        owner,
                        expires_at,
                    ),
                )

    def revoke(self, principal, capture):
        require(current_target() is None)
        with self.pool.connection() as conn:
            owner = self._owner(conn, principal)
            conn.execute(
                """INSERT INTO jefit_review_stops(target_id,reviewer) VALUES (%s,%s)
                         ON CONFLICT DO NOTHING""",
                (capture, owner),
            )

    def history(self, window):
        """Local projection for an already authorized profile reader. No provider I/O."""
        try:
            source = self.registry.select("jefit", profile_id=window.profile_id)
            with self.registry.lease(source) as conn:
                row, grant = self._latest(conn, source, window, history=True)
                if grant["overlap_days"] is not None:
                    # The latest attempt gates freshness. Retain earlier closed days
                    # from the same grant, replacing entire overlapping windows.
                    from pete_e.domain.workout_evidence import SavedActivity
                    from zoneinfo import ZoneInfo

                    require(row["coverage"] in {"partial", "empty"})
                    captures = (
                        conn.cursor(row_factory=dict_row)
                        .execute(
                            """SELECT * FROM jefit_daily_reads WHERE grant_id=%s
                        AND start_date<=%s AND end_date>=%s
                        ORDER BY revision DESC""",
                            (grant["id"], window.cutoff, window.start),
                        )
                        .fetchall()
                    )
                    covered, sessions = set(), {}
                    zone = ZoneInfo(window.timezone)
                    for capture in captures:
                        days = {
                            capture["start_date"] + timedelta(days=n)
                            for n in range(
                                (capture["end_date"] - capture["start_date"]).days + 1
                            )
                        }
                        if not days <= covered:
                            trees = conn.execute(
                                "SELECT facts,omissions FROM jefit_sessions WHERE target_id=%s ORDER BY ordinal",
                                (capture["target_id"],),
                            ).fetchall()
                            activity = daily_history(source, window, capture, trees)
                            if isinstance(activity, SavedActivity):
                                for session in activity.saved:
                                    if (
                                        session.performed_at.astimezone(zone).date()
                                        not in covered
                                    ):
                                        sessions.setdefault(
                                            session.session_ref, session
                                        )
                        covered.update(days)
                    return (
                        SavedActivity(
                            window,
                            saved=tuple(
                                sorted(sessions.values(), key=lambda w: w.performed_at)
                            ),
                        )
                        if sessions
                        else ObservedHistory(window)
                    )
                saved = conn.execute(
                    """SELECT s.saved_pairs FROM jefit_save_reviews s
                  JOIN auth_users u ON u.id::text=s.reviewer AND u.is_active
                  JOIN auth_user_roles r ON r.user_id=u.id AND r.role_name='owner'
                  WHERE s.target_id=%s AND s.digest=%s AND s.grant_id=%s AND s.policy=1
                  AND clock_timestamp() BETWEEN s.reviewed_at AND s.expires_at
                  AND NOT EXISTS (SELECT FROM jefit_review_stops WHERE target_id=s.target_id)
                  FOR SHARE""",
                    (row["target_id"], row["digest"], grant["id"]),
                ).fetchone()
                require(saved)
                review = SaveReview(
                    window,
                    source.id,
                    source.account_id,
                    row["target_id"],
                    frozenset(map(tuple, saved[0])),
                    operator_approved=True,
                    identity_and_scope_verified=True,
                    current_trees_verified=True,
                    fresh_complete_window_verified=True,
                    individual_pounds_verified=True,
                )
                return self._project(conn, source, window, row, review)
        except Exception:
            return ObservedHistory(window)
