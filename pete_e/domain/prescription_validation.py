"""Fail-closed validation for generated and exported training prescriptions."""

from __future__ import annotations

import math
from decimal import Decimal
from collections.abc import Mapping, Sequence
from typing import Any

from pete_e.domain import schedule_rules
from pete_e.domain.entities import Plan
from pete_e.domain.exercise_performance import (
    ExercisePerformance,
    PerformanceKind,
    PerformancePrescription,
    REPETITION_KINDS,
)


class PrescriptionValidationError(ValueError):
    """Raised when a strength prescription is unsafe to persist or publish."""

    def __init__(self, issues: Sequence[str]):
        cleaned = tuple(str(issue).strip() for issue in issues if str(issue).strip())
        self.issues = cleaned
        super().__init__("Invalid training prescription: " + "; ".join(cleaned))


def _positive_number(value: Any) -> bool:
    if value is None or isinstance(value, bool):
        return False
    try:
        number = float(value)
    except (TypeError, ValueError):
        return False
    return math.isfinite(number) and number > 0


def _positive_int(value: Any) -> bool:
    if not _positive_number(value):
        return False
    number = float(value)
    return number.is_integer()


def validate_performance_prescription(
    metadata: ExercisePerformance,
    prescription: PerformancePrescription,
    *,
    allow_legacy_repetitions: bool = False,
) -> str:
    """Validate canonical targets without converting units or expanding sides.

    Unknown metadata fails by default. The explicit compatibility option validates
    only the old repetition shape, returning ``legacy_repetitions`` so it cannot be
    mistaken for known performance semantics. This does not authorize Wger export.
    """
    issues: list[str] = []
    if metadata.exercise_uuid != prescription.exercise_uuid:
        issues.append("catalog exercise UUID does not match prescription")
    if not _positive_int(prescription.sets):
        issues.append("missing or invalid sets")
    kind = metadata.kind
    legacy = kind == PerformanceKind.UNKNOWN
    if legacy and not allow_legacy_repetitions:
        issues.append("exercise performance metadata is unknown")
    if kind in REPETITION_KINDS or legacy:
        if not _positive_int(prescription.repetitions):
            issues.append("missing or invalid repetitions")
        if prescription.duration_seconds is not None:
            issues.append("repetition prescription cannot contain duration_seconds")
    else:
        if not _positive_number(prescription.duration_seconds):
            issues.append("duration_seconds must be finite and positive")
        if prescription.repetitions is not None:
            issues.append("timed prescription cannot contain repetitions")

    load = prescription.external_load_kg
    if kind in {PerformanceKind.WEIGHTED_REPETITIONS, PerformanceKind.WEIGHTED_HOLD}:
        if not _positive_number(load):
            issues.append("weighted performance requires positive external_load_kg")
    elif load is not None:
        # Bodyweight can include added load; null and zero remain distinct.
        if isinstance(load, bool) or not (_positive_number(load) or load == 0):
            issues.append("external_load_kg must be finite and nonnegative")
        elif kind in {PerformanceKind.DURATION_HOLD, PerformanceKind.TIME_ACTIVITY} and load != 0:
            issues.append("unweighted timed performance cannot contain external load")
    if issues:
        raise PrescriptionValidationError(issues)
    return "legacy_repetitions" if legacy else "explicit"


def required_training_max_codes() -> tuple[str, ...]:
    """Return the stable lift codes needed to build percentage prescriptions."""

    codes = {
        schedule_rules.LIFT_CODE_BY_ID[exercise_id]
        for exercise_id in schedule_rules.MAIN_LIFT_BY_DOW.values()
        if exercise_id in schedule_rules.LIFT_CODE_BY_ID
    }
    return tuple(sorted(codes))


def calculate_target_weight(training_max: Any, percent_1rm: Any, *, legacy_grid: bool = True) -> float:
    """Owned plans defer rounding until the inventory is locked for persistence."""

    if not _positive_number(training_max) or not _positive_number(percent_1rm):
        raise PrescriptionValidationError(
            ["training max and percentage must both be finite positive numbers"]
        )
    if legacy_grid:
        target = round((float(training_max) * float(percent_1rm) / 100.0) / 2.5) * 2.5
    else:
        target = float(Decimal(str(training_max)) * Decimal(str(percent_1rm)) / 100)
    if not _positive_number(target):
        raise PrescriptionValidationError(
            ["training max and percentage produce a non-positive target weight"]
        )
    return target


def validate_training_maxes(training_maxes: Mapping[str, Any]) -> None:
    """Require a finite, positive training max for every programmed main lift."""

    if not isinstance(training_maxes, Mapping):
        raise PrescriptionValidationError(["training max data is unavailable"])
    missing = [
        lift_code
        for lift_code in required_training_max_codes()
        if not _positive_number(training_maxes.get(lift_code))
    ]
    if missing:
        raise PrescriptionValidationError(
            ["missing or invalid training max(es): " + ", ".join(missing)]
        )


def validate_plan_prescriptions(plan: Plan) -> None:
    """Validate exercise values in a generated domain plan before persistence."""

    issues: list[str] = []
    for week in plan.weeks:
        for workout in week.workouts:
            exercise = workout.exercise
            if exercise is None or workout.is_cardio:
                continue
            details = workout.details if isinstance(workout.details, Mapping) else {}
            if str(details.get("session_type") or "").strip().lower() == schedule_rules.STRETCH_SESSION_TYPE:
                continue

            label = f"week {week.week_number}, day {workout.day_of_week}, {exercise.name}"
            if not _positive_int(exercise.sets):
                issues.append(f"{label}: missing or invalid sets")
            if "performance" in details:
                from pete_e.domain.performance_targets import validate_target
                validate_target(details, exercise.sets, exercise.reps, exercise.weight_target, workout.percent_1rm)
            elif not _positive_int(exercise.reps):
                issues.append(f"{label}: missing or invalid reps")
            if workout.percent_1rm is not None:
                if not _positive_number(workout.percent_1rm):
                    issues.append(f"{label}: missing or invalid percentage")
                if not _positive_number(exercise.weight_target):
                    issues.append(f"{label}: missing or invalid target weight")

    if issues:
        raise PrescriptionValidationError(issues)


def validate_wger_payload_prescriptions(payload: Mapping[str, Any]) -> None:
    """Validate an assembled Wger payload before any remote mutation occurs."""

    issues: list[str] = []
    days = payload.get("days")
    if not isinstance(days, list):
        return

    for day in days:
        if not isinstance(day, Mapping):
            continue
        day_of_week = day.get("day_of_week")
        exercises = day.get("exercises")
        if not isinstance(exercises, list):
            continue
        for entry in exercises:
            if not isinstance(entry, Mapping):
                continue
            details = entry.get("details")
            details_map = details if isinstance(details, Mapping) else {}
            session_type = str(details_map.get("session_type") or "").strip().lower()
            if bool(entry.get("is_cardio")) or session_type == schedule_rules.STRETCH_SESSION_TYPE:
                continue
            if entry.get("exercise") is None:
                continue

            label = str(entry.get("exercise_name") or f"exercise {entry.get('exercise')}")
            prefix = f"day {day_of_week}, {label}"
            if not _positive_int(entry.get("sets")):
                issues.append(f"{prefix}: missing or invalid sets")
            if "performance" in details_map:
                from pete_e.domain.performance_targets import validate_target
                validate_target(details_map, entry.get("sets"), entry.get("reps"), entry.get("target_weight_kg"), entry.get("percent_1rm"))
            elif not _positive_int(entry.get("reps")):
                issues.append(f"{prefix}: missing or invalid reps")
            if entry.get("percent_1rm") is not None:
                if not _positive_number(entry.get("percent_1rm")):
                    issues.append(f"{prefix}: missing or invalid percentage")
                if not _positive_number(entry.get("target_weight_kg")):
                    issues.append(f"{prefix}: missing or invalid target weight")

    if issues:
        raise PrescriptionValidationError(issues)


__all__ = [
    "PrescriptionValidationError",
    "calculate_target_weight",
    "required_training_max_codes",
    "validate_plan_prescriptions",
    "validate_performance_prescription",
    "validate_training_maxes",
    "validate_wger_payload_prescriptions",
]
