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
