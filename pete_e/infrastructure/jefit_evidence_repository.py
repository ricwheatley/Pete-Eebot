"""Leased observations and atomic command receipts."""

from datetime import date
from hashlib import sha256
import json
from uuid import UUID

from psycopg.types.json import Jsonb

from pete_e.domain.command_target import current_target
from pete_e.domain.jefit_evidence import observations
from pete_e.domain.jefit_import import bounds, reconcile, CONFLICTS
from pete_e.domain.jefit_review import reviewed_history
from pete_e.infrastructure.jefit_reader import SessionsReader
from pete_e.domain.provider_connection import ConnectionUnavailable
from pete_e.domain.workout_evidence import WorkoutEvidence, ObservedHistory


class PostgresJefitEvidenceRepository:
    def __init__(self, registry, credentials):
        self.registry = registry
        self.credentials = credentials

    @staticmethod
    def _target(binding):
        target = current_target()
        if (
            not target
            or target.operation != "jefit_evidence_offline"
            or binding.provider != "jefit"
        ):
            raise ConnectionUnavailable("Offline JEFIT target required")
        return target

    def ingest(self, binding, reader):
        target = self._target(binding)
        dates = [date.fromisoformat(target.parameters[k]) for k in ("start", "end")]
        if target.parameters != dict(zip(("start", "end"), map(date.isoformat, dates))):
            raise ValueError("Invalid command parameters")
        lower, upper = bounds(*dates, binding.timezone_name)
        with self.registry.lease(binding) as conn:
            self.credentials.read(binding)
            return self._ingest_under_lease(conn, target, binding, reader, lower, upper)

    def _ingest_under_lease(self, conn, target, binding, reader, lower, upper):
        prior = conn.execute(
            """SELECT coverage, omissions FROM jefit_imports
            WHERE target_id=%s AND profile_id=%s AND connection_id=%s""",
            (target.id, binding.profile_id, binding.id),
        ).fetchone()
        if prior:
            codes = conn.execute(
                "SELECT omissions FROM jefit_sessions WHERE target_id=%s",
                (target.id,),
            )
            return self._receipt(binding, target, prior[0], prior[1], codes)
        sessions, coverage, reason = reader.read_under_lease(
            binding, self.credentials, target.parameters, lower, upper
        )
        issues = {reason} if reason else set()
        if isinstance(reader, SessionsReader):
            issues.add("data_only_unverified")
        if coverage != "unavailable":
            rows = [facts for facts, _ in observations(sessions, binding.account_id)]
            with conn.cursor(name="prior_jefit") as history:
                history.execute(
                    """SELECT s.facts FROM jefit_sessions s
                    JOIN profile_command_targets t ON t.id=s.target_id
                    WHERE s.profile_id=%s AND s.connection_id=%s AND s.account_id=%s AND t.operation=%s""",
                    (
                        binding.profile_id,
                        binding.id,
                        binding.account_id,
                        target.operation,
                    ),
                )
                issues.update(reconcile(history, rows, lower, upper))
        self.credentials.read(binding)
        return self._record(conn, target, binding, sessions, coverage, sorted(issues))

    def review(self, binding, window, approval=None):
        """Synthetic rehearsal only. Never select via the audit pointer."""
        target = self._target(binding)
        if (
            window.profile_id != binding.profile_id
            or window.timezone != target.timezone_name
        ):
            raise ConnectionUnavailable("Unrelated history")
        with self.registry.lease(binding) as conn:
            self.credentials.read(binding)
            latest = conn.execute(
                """SELECT target_id, coverage, omissions, start_date, end_date
                   FROM jefit_imports WHERE profile_id=%s AND connection_id=%s AND account_id=%s
                   AND target_id IN (SELECT id FROM profile_command_targets WHERE operation='jefit_evidence_offline') ORDER BY revision DESC LIMIT 1""",
                (binding.profile_id, binding.id, binding.account_id),
            ).fetchone()
            if (
                not latest
                or str(latest[0]) != target.id
                or latest[3:] != (window.start, window.cutoff)
                or not target.actor.get("workout_phase", "").startswith("offline:")
            ):
                return ObservedHistory(window)
            first_day = date.fromisoformat(target.actor["workout_phase"].split(":")[1])
            if window.start < first_day:
                return ObservedHistory(window)
            rows = conn.execute(
                """SELECT facts, omissions FROM jefit_sessions
                   WHERE target_id=%s AND profile_id=%s AND connection_id=%s AND account_id=%s
                   ORDER BY ordinal""",
                (latest[0], binding.profile_id, binding.id, binding.account_id),
            ).fetchall()
            return reviewed_history(binding, window, approval, *latest[:3], rows)

    def record(self, binding, *, sessions, coverage, omissions=()) -> WorkoutEvidence:
        target = self._target(binding)
        omissions = tuple(omissions)
        if "data_only_unverified" in omissions:
            raise ValueError("Wire provenance requires a validated read")
        with self.registry.lease(binding) as conn:
            self.credentials.read(binding)
            return self._record(conn, target, binding, sessions, coverage, omissions)

    def _record(self, conn, target, binding, sessions, coverage, omissions):
        start, end = (
            date.fromisoformat(target.parameters[k]) for k in ("start", "end")
        )
        if start > end or coverage not in {
            "partial",
            "empty",
            "unavailable",
            "stale",
            "unsupported",
        }:
            raise ValueError("Invalid observation window or coverage")
        omissions = tuple(omissions)
        if set(omissions) - {
            *CONFLICTS,
            "data_only_unverified",
            "access",
            "limit",
            "entitlement_required",
            "insufficient_scope",
            "forbidden_resource",
            "cache_unverified",
            "hidden_logs_possible",
            "missing_session",
            "revision_uncertain",
            "truncated",
            "missing_page",
            "cache",
            "units",
            "malformed",
            "unsupported",
        }:
            raise ValueError("Unknown omission")
        rows = observations(sessions, binding.account_id)
        if coverage in {"empty", "unavailable"} and rows:
            raise ValueError("Unexpected session evidence")
        revision = UUID(target.id)
        digest = sha256(
            json.dumps(
                [coverage, omissions, rows], sort_keys=True, allow_nan=False
            ).encode()
        ).hexdigest()
        prior = conn.execute(
            "SELECT digest FROM jefit_imports WHERE target_id=%s", (revision,)
        ).fetchone()
        if prior:
            if prior[0] != digest:
                raise ConnectionUnavailable("Conflicting observation retry")
        else:
            owner = (revision, binding.profile_id, binding.id)
            conn.execute(
                """INSERT INTO jefit_imports
                (target_id,profile_id,connection_id,account_id,start_date,end_date,coverage,omissions,session_count,digest)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    *owner,
                    binding.account_id,
                    start,
                    end,
                    coverage,
                    list(omissions),
                    len(rows),
                    digest,
                ),
            )
            for ordinal, (facts, reasons) in enumerate(rows):
                conn.execute(
                    """INSERT INTO jefit_sessions
                    (target_id,profile_id,connection_id,ordinal,facts,omissions)
                    VALUES (%s,%s,%s,%s,%s,%s)""",
                    (*owner, ordinal, Jsonb(facts), reasons),
                )
        return self._receipt(
            binding, target, coverage, omissions, ((codes,) for _, codes in rows)
        )

    @staticmethod
    def _receipt(binding, target, coverage, omissions, rows):
        revision = UUID(target.id)
        reasons = {reason for (codes,) in rows for reason in codes}
        reasons.update(omissions)
        reasons.update(
            ("coverage_unverified", "completion_unverified", "units_unverified")
        )
        return WorkoutEvidence(
            binding.profile_id,
            binding.id,
            revision,
            coverage,
            tuple(sorted(reasons)),
            (),
        )
