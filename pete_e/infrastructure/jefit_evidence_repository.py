"""Offline storage only. No reader, schedule or composition registers this operation."""

from datetime import date
from hashlib import sha256
import json
from uuid import UUID

from psycopg.types.json import Jsonb

from pete_e.domain.command_target import current_target
from pete_e.domain.jefit_evidence import observations
from pete_e.domain.provider_connection import ConnectionUnavailable
from pete_e.domain.workout_evidence import WorkoutEvidence


class PostgresJefitEvidenceRepository:
    def __init__(self, registry, credentials):
        self.registry = registry
        self.credentials = credentials

    def record(self, binding, *, sessions, coverage, omissions=()) -> WorkoutEvidence:
        target = current_target()
        if (
            not target
            or target.operation != "jefit_evidence_offline"
            or binding.provider != "jefit"
        ):
            raise ConnectionUnavailable("Offline JEFIT target required")
        with self.registry.lease(binding) as conn:
            self.credentials.read(binding)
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
                "access",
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
            reasons = {reason for _, codes in rows for reason in codes}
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
