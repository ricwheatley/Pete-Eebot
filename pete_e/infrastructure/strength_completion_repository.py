"""Profile-owned operator reports on historical strength prescriptions."""

from datetime import date, datetime
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from psycopg.types.json import Jsonb

from pete_e.domain.provider_connection import ConnectionUnavailable
from pete_e.domain.prescription_validation import validate_plan_prescriptions
from pete_e.infrastructure.mappers import PlanMapper
from pete_e.infrastructure.wger_evidence_repository import (
    PostgresWgerEvidenceRepository,
    json_value,
)


def positive_id(value):
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("An explicit positive persisted ID is required")
    return value


class StrengthCompletionRepository:
    def __init__(self, pool):
        self.evidence = PostgresWgerEvidenceRepository(pool)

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
