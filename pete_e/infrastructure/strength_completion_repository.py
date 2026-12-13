"""Retained local completion reports and revision-verified personal unlock grants."""

from contextlib import contextmanager
from dataclasses import asdict
from datetime import date, datetime, timedelta
from uuid import UUID, NAMESPACE_URL, uuid4, uuid5
from zoneinfo import ZoneInfo
import hashlib
import json

from psycopg.types.json import Jsonb

from pete_e.domain.provider_connection import ConnectionUnavailable
from pete_e.domain.prescription_validation import validate_plan_prescriptions
from pete_e.domain.strength_difficulty import next_cap, nondeclining_count
from pete_e.domain.strength_facts import evidence_status
from pete_e.infrastructure.connection_repository import PostgresConnectionRepository
from pete_e.infrastructure.mappers import PlanMapper
from pete_e.infrastructure.wger_evidence_repository import (
    PostgresWgerEvidenceRepository,
    json_value,
)


def positive_id(value):
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("An explicit positive persisted ID is required")
    return value


def digest(value):
    return hashlib.sha256(
        json.dumps(json_value(value), sort_keys=True).encode()
    ).hexdigest()


class StrengthCompletionRepository:
    def __init__(self, pool):
        self.pool = pool
        self.evidence = PostgresWgerEvidenceRepository(pool)
        self.registry = PostgresConnectionRepository(pool)

    def _profile(self, cur, profile_id):
        positive_id(profile_id)
        cur.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,15))", (str(profile_id),)
        )
        cur.execute(
            "SELECT timezone FROM user_profiles WHERE id=%s AND is_active FOR SHARE",
            (profile_id,),
        )
        row = cur.fetchone()
        if not row:
            raise ConnectionUnavailable("Completion requires an active exact profile")
        return row["timezone"]

    def _prescription(self, cur, profile_id, workout_id):
        cur.execute(
            """SELECT to_jsonb(w) AS workout, p.id AS plan_id,p.profile_id,
            p.start_date,week.week_number,e.uuid AS exercise_uuid,athlete.timezone
            FROM training_plan_workouts w
            JOIN training_plan_weeks week ON week.id=w.week_id
            JOIN training_plans p ON p.id=week.plan_id
            JOIN user_profiles athlete ON athlete.id=p.profile_id
            JOIN wger_exercise e ON e.id=w.exercise_id
            WHERE w.id=%s AND p.profile_id=%s AND NOT w.is_cardio
            FOR SHARE OF p,week,w,e,athlete""",
            (workout_id, profile_id),
        )
        row = cur.fetchone()
        if not row:
            raise ConnectionUnavailable("Prescribed occurrence is unavailable")
        return json_value(row)

    def _previous(self, cur, profile_id, workout_id):
        cur.execute(
            "SELECT report_id FROM strength_completion_current WHERE profile_id=%s AND workout_id=%s",
            (profile_id, workout_id),
        )
        row = cur.fetchone()
        return str(row["report_id"]) if row else None

    def review(self, *, profile_id, workout_id, status, performed_on, reason):
        positive_id(workout_id)
        with self.evidence.cursor() as cur:
            zone = self._profile(cur, profile_id)
            self._report_values(status, performed_on, reason, zone)
            prescription = self._prescription(cur, profile_id, workout_id)
            return dict(
                id=str(uuid4()),
                profile_id=profile_id,
                workout_id=workout_id,
                previous_id=self._previous(cur, profile_id, workout_id),
                status=status,
                performed_on=performed_on.isoformat() if performed_on else None,
                reason=reason,
                prescription=prescription,
            )

    @staticmethod
    def _report_values(status, performed_on, reason, zone):
        if status not in {"completed", "not_completed", "unknown"}:
            raise ValueError("Invalid completion status")
        if (status == "completed") != (performed_on is not None):
            raise ValueError(
                "Only completed reports require an explicit performed date"
            )
        if performed_on and performed_on > datetime.now(ZoneInfo(zone)).date():
            raise ValueError("A completion cannot be reported in the future")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("An explicit report reason is required")

    def record(self, request, *, actor):
        required = {
            "id",
            "profile_id",
            "workout_id",
            "previous_id",
            "status",
            "performed_on",
            "reason",
            "prescription",
        }
        if set(request) != required or not isinstance(actor, str) or not actor.strip():
            raise ValueError("Invalid completion report request")
        identity = UUID(request["id"])
        profile_id, workout_id = (
            positive_id(request["profile_id"]),
            positive_id(request["workout_id"]),
        )
        performed = (
            date.fromisoformat(request["performed_on"])
            if request["performed_on"]
            else None
        )
        with self.evidence.cursor() as cur:
            zone = self._profile(cur, profile_id)
            self._report_values(request["status"], performed, request["reason"], zone)
            cur.execute(
                "SELECT request,actor FROM strength_completion_reports WHERE id=%s",
                (identity,),
            )
            saved = cur.fetchone()
            if saved:
                if saved["request"] != request or saved["actor"] != actor:
                    raise ValueError(
                        "Completion request ID has different content or actor"
                    )
                return str(identity)  # Never republish a superseded report on retry.
            prescription = self._prescription(cur, profile_id, workout_id)
            if prescription != request["prescription"]:
                raise ConnectionUnavailable(
                    "Reviewed prescription changed; review again"
                )
            if request["status"] == "completed":
                details = prescription["workout"].get("details") or {}
                if (
                    "performance" in details
                    and details["performance"]["exercise_uuid"]
                    != prescription["exercise_uuid"]
                ):
                    raise ConnectionUnavailable("Prescribed exercise identity changed")
                # A report cannot make an invalid loaded prescription complete.
                validate_plan_prescriptions(
                    PlanMapper().from_rows(
                        {"start_date": date.fromisoformat(prescription["start_date"])},
                        [
                            {
                                **prescription["workout"],
                                "week_number": prescription["week_number"],
                            }
                        ],
                    )
                )
            if self._previous(cur, profile_id, workout_id) != request["previous_id"]:
                raise ConnectionUnavailable(
                    "Completion report changed; review the correction"
                )
            cur.execute(
                """INSERT INTO strength_completion_reports
                (id,profile_id,plan_id,week_id,workout_id,previous_id,status,performed_on,actor,reason,prescription,request)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    identity,
                    profile_id,
                    prescription["plan_id"],
                    prescription["workout"]["week_id"],
                    workout_id,
                    request["previous_id"],
                    request["status"],
                    performed,
                    actor,
                    request["reason"],
                    Jsonb(prescription),
                    Jsonb(request),
                ),
            )
            cur.execute(
                """INSERT INTO strength_completion_current VALUES (%s,%s,%s)
                ON CONFLICT (profile_id,workout_id) DO UPDATE SET report_id=EXCLUDED.report_id""",
                (profile_id, workout_id, identity),
            )
        return str(identity)

    @contextmanager
    def _scope(self, profile_id):
        positive_id(profile_id)
        binding = self.registry.select("wger", profile_id=profile_id)
        with self.registry.lease(binding):
            with self.evidence.cursor() as cur:
                # Same lock order as ingestion/assessment, then local reports.
                self.evidence._source(cur, binding)
                zone = self._profile(cur, profile_id)
                if zone != binding.timezone_name:
                    raise ConnectionUnavailable("Difficulty day conventions differ")
                yield cur, binding, zone

    def _inputs(self, cur, binding, cutoff, cap, last_unlock, *, fresh):
        start, end = cutoff - timedelta(weeks=26), cutoff - timedelta(days=1)
        # Lock shared eligibility while deriving; it is never completion authority.
        cur.execute(
            "SELECT * FROM exercise_programming_metadata ORDER BY exercise_id FOR SHARE"
        )
        metadata = [
            r
            for r in cur.fetchall()
            if any(
                r[k]
                for k in (
                    "eligible_core",
                    "eligible_bench_assistance",
                    "eligible_squat_assistance",
                    "eligible_ohp_assistance",
                    "eligible_deadlift_assistance",
                )
            )
        ]
        exercise_ids = [
            r["exercise_id"] for r in metadata if 1 <= r["difficulty"] <= cap
        ]
        cur.execute(
            """SELECT w.id FROM training_plan_workouts w
            JOIN training_plan_weeks week ON week.id=w.week_id
            JOIN training_plans p ON p.id=week.plan_id
            WHERE p.profile_id=%s AND NOT w.is_cardio AND w.exercise_id=ANY(%s)
            AND p.start_date+(week.week_number-1)*7+w.day_of_week-1 BETWEEN %s AND %s
            ORDER BY w.id FOR SHARE OF p,week,w""",
            (binding.profile_id, [r["exercise_id"] for r in metadata], start, end),
        )
        ids = [r["id"] for r in cur.fetchall()]
        reports, completed, at_cap = [], 0, 0
        for workout_id in ids:
            prescription = self._prescription(cur, binding.profile_id, workout_id)
            difficulty = prescription["workout"]["programmed_difficulty"]
            if difficulty is None:
                raise ConnectionUnavailable("Programmed difficulty is unknown")
            if not 1 <= difficulty <= cap:
                continue
            cur.execute(
                """SELECT r.* FROM strength_completion_current c
                JOIN strength_completion_reports r ON r.id=c.report_id
                WHERE c.profile_id=%s AND c.workout_id=%s""",
                (binding.profile_id, workout_id),
            )
            report = cur.fetchone()
            if (
                not report
                or report["prescription"] != prescription
                or report["status"] == "unknown"
            ):
                raise ConnectionUnavailable(
                    "Current reported completion is unavailable"
                )
            if report["performed_on"] and report["performed_on"] > end:
                raise ConnectionUnavailable(
                    "Reported completion occurred after this cutoff"
                )
            reports.append(json_value(report))
            if report["status"] == "completed":
                completed += 1
                at_cap += difficulty == cap
        if not reports:
            raise ConnectionUnavailable(
                "No reported prescribed occurrences in the window"
            )
        evidence = self.evidence._read(cur, binding, exercise_ids, start, end)
        status = evidence_status(evidence) if fresh else evidence.status
        if status != "available":
            raise ConnectionUnavailable(f"Difficulty observation evidence is {status}")
        try:
            nondeclining = nondeclining_count(evidence.rows)
        except ValueError as exc:
            raise ConnectionUnavailable(str(exc)) from exc
        cur.execute(
            """SELECT min(r.date) AS first FROM wger_evidence_current c
            JOIN wger_evidence_rows r USING (connection_id,remote_id,import_id)
            WHERE c.connection_id=%s AND r.omission_reason IS NULL AND r.date<=%s""",
            (binding.id, end),
        )
        first_date = cur.fetchone()["first"]
        first = self.evidence._read(cur, binding, None, first_date, first_date)
        if (evidence_status(first) if fresh else first.status) != "available":
            raise ConnectionUnavailable(
                "Earliest owned history is unavailable or stale"
            )
        facts = dict(
            strength_history_days=(cutoff - first_date).days,
            planned_occurrences=len(reports),
            completed_occurrences=completed,
            completion_ratio=round(completed / len(reports), 3),
            completed_occurrences_at_current_cap=at_cap,
            nondeclining_exercise_count=nondeclining,
            days_since_last_unlock=(cutoff - last_unlock).days
            if last_unlock
            else 999999,
        )
        return json_value(
            dict(
                facts=facts,
                reports=reports,
                metadata=metadata,
                evidence=asdict(evidence),
                first=asdict(first),
            )
        )

    def _chain(self, cur, profile_id):
        cur.execute(
            "SELECT grant_id FROM strength_difficulty_current WHERE profile_id=%s",
            (profile_id,),
        )
        current = cur.fetchone()
        identity = current["grant_id"] if current else None
        chain = []
        while identity:
            cur.execute(
                "SELECT * FROM strength_difficulty_grants WHERE id=%s AND profile_id=%s",
                (identity, profile_id),
            )
            grant = cur.fetchone()
            if not grant or len(chain) >= 8:
                raise ConnectionUnavailable("Invalid difficulty grant chain")
            chain.append(grant)
            identity = grant["previous_id"]
        return list(reversed(chain))

    @staticmethod
    def _result(
        profile_id,
        cap=2,
        *,
        available=False,
        reason=None,
        facts=None,
        grant=None,
        binding=None,
        cutoff=None,
    ):
        return dict(
            profile_id=profile_id,
            current_cap=cap,
            source="scoped_reported_completion",
            grant_id=str(grant) if grant else None,
            evidence=dict(
                available=available,
                status="available" if available else "unavailable",
                reason=reason,
                completion_kind="operator_reported",
                connection_id=str(binding.id) if binding else None,
                installation_id=str(binding.installation_id) if binding else None,
                timezone=binding.timezone_name if binding else None,
                as_of_date=cutoff.isoformat() if cutoff else None,
                window_start=(cutoff - timedelta(weeks=26)).isoformat()
                if cutoff
                else None,
                window_end=(cutoff - timedelta(days=1)).isoformat() if cutoff else None,
                **(facts or {}),
            ),
        )

    def difficulty(self, profile_id, *, as_of_date=None, reassess=False):
        try:
            with self._scope(profile_id) as (cur, binding, zone):
                today = datetime.now(ZoneInfo(zone)).date()
                cutoff = min(as_of_date or today, today)
                chain = self._chain(cur, profile_id)
                if chain and cutoff < chain[-1]["as_of_date"]:
                    raise ConnectionUnavailable(
                        "Historical new selection is unavailable"
                    )
                cap, last, previous = 2, None, None
                if not reassess:
                    for grant in chain:
                        try:
                            inputs = self._inputs(
                                cur,
                                binding,
                                grant["as_of_date"],
                                cap,
                                last,
                                fresh=False,
                            )
                            if (
                                inputs != grant["inputs"]
                                or grant["connection_id"] != binding.id
                                or next_cap(cap, inputs["facts"]) != grant["cap"]
                            ):
                                raise ConnectionUnavailable("Difficulty inputs changed")
                        except ConnectionUnavailable:
                            return self._result(
                                profile_id,
                                reason="reassessment_required",
                                binding=binding,
                                cutoff=cutoff,
                            )
                        cap, last, previous = (
                            grant["cap"],
                            grant["as_of_date"],
                            grant["id"],
                        )
                dates = (
                    sorted({g["as_of_date"] for g in chain} | {cutoff})
                    if reassess
                    else [cutoff]
                )
                for evaluation_date in dates:
                    try:
                        inputs = self._inputs(
                            cur, binding, evaluation_date, cap, last, fresh=True
                        )
                    except ConnectionUnavailable as exc:
                        if reassess:
                            raise  # Entire transaction rolls back, including any rebuilt grants.
                        return self._result(
                            profile_id,
                            reason=str(exc),
                            grant=previous,
                            binding=binding,
                            cutoff=cutoff,
                        )
                    updated = next_cap(cap, inputs["facts"])
                    if updated > cap:
                        identity = uuid5(
                            NAMESPACE_URL,
                            digest(
                                [binding.id, previous, evaluation_date, updated, inputs]
                            ),
                        )
                        cur.execute(
                            """INSERT INTO strength_difficulty_grants
                            (id,profile_id,connection_id,previous_id,as_of_date,cap,inputs)
                            VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                            (
                                identity,
                                profile_id,
                                binding.id,
                                previous,
                                evaluation_date,
                                updated,
                                Jsonb(inputs),
                            ),
                        )
                        cap, last, previous = updated, evaluation_date, identity
                cur.execute(
                    """INSERT INTO strength_difficulty_current VALUES (%s,%s,%s)
                    ON CONFLICT (profile_id) DO UPDATE SET grant_id=EXCLUDED.grant_id
                    WHERE strength_difficulty_current.connection_id=EXCLUDED.connection_id""",
                    (profile_id, binding.id, previous),
                )
                return self._result(
                    profile_id,
                    cap,
                    available=True,
                    facts=inputs["facts"],
                    grant=previous,
                    binding=binding,
                    cutoff=cutoff,
                )
        except ConnectionUnavailable as exc:
            if reassess:
                raise
            return self._result(profile_id, reason=str(exc))
