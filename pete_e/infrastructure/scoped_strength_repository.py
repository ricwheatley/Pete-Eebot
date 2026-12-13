"""On-demand facts from leased, immutable Wger source authority."""

from pete_e.domain.provider_connection import ConnectionUnavailable
from pete_e.domain.strength_facts import (
    daily_strength_history,
    muscle_volume,
    repetition_facts,
)
from pete_e.infrastructure.wger_evidence_repository import (
    PostgresWgerEvidenceRepository,
)


class ScopedStrengthRepository:
    def __init__(self, pool):
        self.evidence = PostgresWgerEvidenceRepository(pool)

    def facts(self, profile_id, start_date, end_date):
        with self.evidence.for_profile(
            profile_id, start_date=start_date, end_date=end_date
        ) as evidence:
            return repetition_facts(evidence)

    def history(self, profile_id, start_date, end_date, *, timezone_name):
        with self.evidence.for_profile(
            profile_id, start_date=start_date, end_date=end_date
        ) as evidence:
            if evidence.binding.timezone_name != timezone_name:
                raise ConnectionUnavailable(
                    "Strength and health day conventions differ"
                )
            return daily_strength_history(evidence)

    def comparison(self, profile_id, plan_id, start_date, end_date):
        """Compare external kg volume, never claim prescription completion.

        A missing represented muscle, unknown target/load, absent catalog mapping,
        or incomplete response cannot be replaced with zero non-adherence.
        """
        try:
            with self.evidence.for_profile(
                profile_id, start_date=start_date, end_date=end_date
            ) as evidence:
                facts = repetition_facts(evidence)
                if facts["load_status"] != "available":
                    return {**facts, "status": facts["load_status"]}
                with self.evidence.cursor() as cur:
                    cur.execute(
                        "SELECT profile_id,start_date FROM training_plans WHERE id=%s FOR SHARE",
                        (plan_id,),
                    )
                    plan = cur.fetchone()
                    if not plan or plan["profile_id"] != profile_id:
                        raise ConnectionUnavailable("Comparison plan ownership changed")
                    if (start_date - plan["start_date"]).days < 0 or (
                        start_date - plan["start_date"]
                    ).days % 7:
                        return {
                            **facts,
                            "status": "unavailable",
                            "reason": "incompatible_plan_window",
                        }
                    cur.execute(
                        "SELECT timezone FROM user_profiles WHERE id=%s", (profile_id,)
                    )
                    if cur.fetchone()["timezone"] != evidence.binding.timezone_name:
                        return {
                            **facts,
                            "status": "unavailable",
                            "reason": "incompatible_day_convention",
                        }
                    cur.execute(
                        """SELECT w.* FROM training_plan_workouts w
                        JOIN training_plan_weeks week ON week.id=w.week_id
                        JOIN training_plans p ON p.id=week.plan_id
                        WHERE p.id=%s AND p.profile_id=%s AND NOT w.is_cardio
                        AND (p.start_date + (week.week_number-1)*7+w.day_of_week-1) BETWEEN %s AND %s""",
                        (plan_id, profile_id, start_date, end_date),
                    )
                    planned = cur.fetchall()
                    if any(
                        (row.get("details") or {}).get("performance", {}).get("kind")
                        == "bodyweight_repetitions"
                        and not row["target_weight_kg"]
                        for row in planned
                    ):
                        return {
                            **facts,
                            "status": "partial",
                            "reason": "no_external_volume_target",
                        }
                    ids = {row["exercise_id"] for row in [*planned, *evidence.rows]}
                    cur.execute(
                        """SELECT exercise_id,muscle_id,max(factor) AS factor FROM (
                        SELECT exercise_id,muscle_id,1.0 AS factor FROM wger_exercise_muscle_primary
                        UNION ALL SELECT exercise_id,muscle_id,0.5 FROM wger_exercise_muscle_secondary
                        ) m WHERE exercise_id=ANY(%s) GROUP BY exercise_id,muscle_id""",
                        (list(ids),),
                    )
                    muscles = {}
                    for row in cur.fetchall():
                        muscles.setdefault(row["exercise_id"], {})[row["muscle_id"]] = (
                            float(row["factor"])
                        )
                if not planned or ids - muscles.keys():
                    return {
                        **facts,
                        "status": "unavailable",
                        "reason": "missing_plan_or_muscle_mapping",
                    }
                targets = muscle_volume(planned, muscles, planned=True)
                actuals = muscle_volume(evidence.rows, muscles)
                if any(r["target_volume_kg"] is None for r in targets) or {
                    r["muscle_id"] for r in targets
                } - {r["muscle_id"] for r in actuals}:
                    return {
                        **facts,
                        "status": "partial",
                        "reason": "unknown_target_or_unobserved_muscle",
                    }
                return {
                    **facts,
                    "status": "available",
                    "planned_rows": targets,
                    "actual_rows": actuals,
                    "comparison_kind": "external_load_volume_proxy",
                    "prescription_completion": "unavailable",
                    "plan_id": plan_id,
                }
        except ConnectionUnavailable:
            return {
                "status": "unavailable",
                "reason": "source_or_plan_authority_unavailable",
            }
