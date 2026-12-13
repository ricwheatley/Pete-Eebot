"""One logical prescription per workout, with optional physical side entries."""

from dataclasses import asdict
from decimal import Decimal

from pete_e.domain.exercise_performance import (
    ExercisePerformance,
    PerformancePrescription,
)
from pete_e.domain.prescription_validation import validate_performance_prescription


def snapshot(rule):
    return {key: str(value) for key, value in asdict(rule).items()}


def validate_target(details, sets, reps, weight, percent):
    rule = ExercisePerformance(**details["performance"])
    seconds = details.get("duration_seconds")
    validate_performance_prescription(
        rule, PerformancePrescription(rule.exercise_uuid, sets, reps, seconds, weight)
    )
    if percent is not None and (
        rule.kind != "weighted_repetitions" or rule.laterality != "bilateral"
    ):
        raise ValueError("Percentage work requires bilateral weighted repetitions")
    amount = seconds if seconds is not None else reps
    if (
        not isinstance(amount, (int, float, Decimal))
        or amount >= 10000
        or Decimal(str(amount)) * 100 % 1
    ):
        raise ValueError("Target exceeds Wger precision")
    return rule


def prepare_generated(plan, dal, profile_id):
    """Apply reviewed rules only to newly generated strength templates."""
    lookup = getattr(dal, "get_exercise_performance_metadata", None)
    if not callable(lookup):
        return
    rows = [
        row
        for week in plan["plan_weeks"]
        for row in week["workouts"]
        if row.get("exercise_id")
        and not row.get("is_cardio")
        and (row.get("details") or {}).get("session_type") != "stretch_routine"
    ]
    rules = lookup(sorted({row["exercise_id"] for row in rows}))
    inventory = None
    for row in rows:
        rule = rules.get(row["exercise_id"])
        if not isinstance(rule, ExercisePerformance) or rule.kind == "unknown":
            continue
        details = dict(row.get("details") or {})
        row["details"] = details
        details["performance"] = snapshot(rule)
        if row.get("percent_1rm") is not None:
            continue
        if inventory is None:
            inventory = dal.generation_equipment(profile_id)
        revision, setups = inventory
        setup = setups.get(str(rule.exercise_uuid), {})
        details["generation_equipment_revision"] = revision
        if rule.performance_unit == "seconds":
            row["reps"] = None
            details.setdefault("duration_seconds", setup.get("generation_seconds"))
        if (
            rule.kind in {"weighted_repetitions", "weighted_hold"}
            and row.get("target_weight_kg") is None
        ):
            row["target_weight_kg"] = setup.get("generation_kg")
        if (
            rule.kind == "bodyweight_repetitions"
            and row.get("target_weight_kg") is None
        ):
            row["target_weight_kg"] = 0
