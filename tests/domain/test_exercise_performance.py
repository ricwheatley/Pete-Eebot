from dataclasses import replace
from math import inf, nan
from uuid import UUID

import pytest

from pete_e.domain.entities import Exercise, Plan, Week, Workout
from pete_e.domain.exercise_performance import (
    ExercisePerformance,
    Laterality,
    LoadUnit,
    PerformanceKind,
    PerformancePrescription,
    PerformanceUnit,
    RepetitionInterpretation,
)
from pete_e.domain.prescription_validation import (
    PrescriptionValidationError,
    validate_performance_prescription,
    validate_plan_prescriptions,
    validate_wger_payload_prescriptions,
)


EXERCISE_UUID = UUID("78d02bdf-0711-4c61-8213-ab219ea0dd02")


def rules(kind, laterality="bilateral", interpretation=None):
    timed = kind in {"duration_hold", "weighted_hold", "time_activity"}
    return ExercisePerformance(
        exercise_uuid=EXERCISE_UUID,
        kind=kind,
        performance_unit="seconds" if timed else "repetitions",
        load_unit="none" if kind in {"duration_hold", "time_activity"} else "kg",
        laterality=laterality,
        repetition_interpretation=interpretation
        or ("not_applicable" if timed else "total"),
        metadata_source="synthetic reviewed test rule, not a production exercise",
    )


@pytest.mark.parametrize(
    "kind,reps,seconds,load",
    [
        ("weighted_repetitions", 5, None, 33),
        ("bodyweight_repetitions", 10, None, None),
        ("bodyweight_repetitions", 10, None, 0),
        ("bodyweight_repetitions", 10, None, 5),
        ("duration_hold", None, 30, None),
        ("duration_hold", None, 60, 0),
        ("weighted_hold", None, 60, 10),
        ("time_activity", None, 1800, None),
    ],
)
def test_canonical_prescriptions_validate_without_unit_or_load_rounding(
    kind, reps, seconds, load
):
    target = PerformancePrescription(EXERCISE_UUID, 3, reps, seconds, load)
    assert validate_performance_prescription(rules(kind), target) == "explicit"
    assert (target.repetitions, target.duration_seconds, target.external_load_kg) == (
        reps,
        seconds,
        load,
    )


@pytest.mark.parametrize(
    "laterality,interpretation,reps",
    [
        ("bilateral", "total", 10),
        ("unilateral", "per_side", 10),
        ("unilateral", "total", 10),
        ("alternating", "per_side", 10),
        ("alternating", "total", 11),
        ("unknown", "unknown", 10),
    ],
)
def test_side_interpretation_is_retained_without_expansion_or_invented_balance(
    laterality, interpretation, reps
):
    metadata = rules("weighted_repetitions", laterality, interpretation)
    target = PerformancePrescription(
        EXERCISE_UUID, 3, repetitions=reps, external_load_kg=12
    )
    validate_performance_prescription(metadata, target)
    assert metadata.laterality == laterality
    assert metadata.repetition_interpretation == interpretation
    assert target.sets == 3 and target.repetitions == reps
    # An odd alternating total does not identify which side performed the extra rep.
    assert not hasattr(target, "left_reps") and not hasattr(target, "right_reps")


def test_unilateral_hold_seconds_are_not_a_repetition_count():
    metadata = rules("duration_hold", "unilateral")
    target = PerformancePrescription(EXERCISE_UUID, 3, duration_seconds=30)
    validate_performance_prescription(metadata, target)
    assert metadata.repetition_interpretation == RepetitionInterpretation.NOT_APPLICABLE
    assert target.repetitions is None and target.duration_seconds == 30


@pytest.mark.parametrize(
    "change",
    [
        {"kind": "distance"},
        {"performance_unit": "minutes"},
        {"load_unit": "lb"},
        {"laterality": "left"},
        {"repetition_interpretation": "per_side"},
        {"metadata_source": " "},
        {"exercise_uuid": "615"},
    ],
)
def test_invalid_or_ambiguous_metadata_is_rejected(change):
    with pytest.raises(ValueError):
        replace(rules("weighted_repetitions"), **change)


def test_unknown_rules_cannot_assert_partial_units_or_sides():
    with pytest.raises(ValueError, match="unknown performance kind"):
        ExercisePerformance(EXERCISE_UUID, performance_unit=PerformanceUnit.REPETITIONS)
    with pytest.raises(ValueError, match="interpretation"):
        rules("bodyweight_repetitions", "unknown", "total")
    with pytest.raises(ValueError, match="timed performance"):
        replace(rules("weighted_hold"), load_unit=LoadUnit.NONE)


@pytest.mark.parametrize(
    "kind,field,value",
    [
        ("weighted_repetitions", "external_load_kg", None),
        ("weighted_repetitions", "external_load_kg", 0),
        ("weighted_hold", "external_load_kg", 0),
        ("bodyweight_repetitions", "external_load_kg", -1),
        ("bodyweight_repetitions", "external_load_kg", nan),
        ("bodyweight_repetitions", "external_load_kg", inf),
        ("bodyweight_repetitions", "external_load_kg", False),
        ("duration_hold", "external_load_kg", 5),
        ("time_activity", "external_load_kg", 5),
        ("duration_hold", "duration_seconds", 0),
        ("duration_hold", "duration_seconds", -30),
        ("duration_hold", "duration_seconds", nan),
        ("duration_hold", "duration_seconds", inf),
        ("duration_hold", "duration_seconds", True),
        ("duration_hold", "repetitions", 30),
        ("weighted_repetitions", "duration_seconds", 30),
        ("weighted_repetitions", "repetitions", 2.5),
        ("weighted_repetitions", "repetitions", True),
        ("weighted_repetitions", "sets", 0),
        ("weighted_repetitions", "sets", 1.5),
    ],
)
def test_invalid_dimensions_and_values_fail_closed(kind, field, value):
    metadata = rules(kind)
    timed = metadata.performance_unit == PerformanceUnit.SECONDS
    target = PerformancePrescription(
        EXERCISE_UUID,
        3,
        None if timed else 5,
        30 if timed else None,
        10 if kind in {"weighted_repetitions", "weighted_hold"} else None,
    )
    with pytest.raises(PrescriptionValidationError):
        validate_performance_prescription(metadata, replace(target, **{field: value}))


def test_uuid_identity_and_unknown_compatibility_are_explicit():
    unknown = ExercisePerformance(EXERCISE_UUID)
    target = PerformancePrescription(EXERCISE_UUID, 3, repetitions=10)
    assert unknown.kind == PerformanceKind.UNKNOWN
    assert unknown.laterality == Laterality.UNKNOWN
    with pytest.raises(PrescriptionValidationError, match="metadata is unknown"):
        validate_performance_prescription(unknown, target)
    assert (
        validate_performance_prescription(
            unknown, target, allow_legacy_repetitions=True
        )
        == "legacy_repetitions"
    )
    with pytest.raises(PrescriptionValidationError, match="UUID"):
        validate_performance_prescription(
            rules("bodyweight_repetitions"), replace(target, exercise_uuid=UUID(int=42))
        )
    with pytest.raises(PrescriptionValidationError, match="duration_seconds"):
        validate_performance_prescription(
            unknown, replace(target, duration_seconds=30), allow_legacy_repetitions=True
        )


@pytest.mark.parametrize("load", [None, 0, 33])
def test_legacy_plan_and_export_repetition_defaults_remain_compatible(load):
    # Deliberately misleading label: no name inference, positive load not universal.
    exercise = Exercise(
        id=615, name="Timed per-side plank", sets=3, reps=10, weight_target=load
    )
    plan = Plan(weeks=[Week(1, workouts=[Workout(None, 1, exercise=exercise)])])
    validate_plan_prescriptions(plan)
    validate_wger_payload_prescriptions(
        {
            "days": [
                {
                    "exercises": [
                        {
                            "exercise": 615,
                            "exercise_name": exercise.name,
                            "sets": 3,
                            "reps": 10,
                            "target_weight_kg": load,
                        }
                    ]
                }
            ]
        }
    )
