from types import SimpleNamespace
from uuid import uuid4

import pytest

from pete_e.domain.exercise_performance import ExercisePerformance
from pete_e.domain.performance_display import sides
from pete_e.domain.performance_targets import prepare_generated, validate_target
from pete_e.domain.weekly_plan_presentation import (
    normalize_weekly_plan_row,
    render_session_text,
)
from pete_e.domain.progression import calibrate_plan_week
from pete_e.domain.strength_facts import muscle_volume
from pete_e.domain.prescription_validation import PrescriptionValidationError


@pytest.mark.parametrize("duration", [30, 60])
def test_generated_plank_is_timed_through_preview_and_progression(duration):
    identity = uuid4()
    rule = ExercisePerformance(
        identity,
        "duration_hold",
        "seconds",
        "none",
        "bilateral",
        "not_applicable",
        "review",
    )
    row = dict(
        id=9, day_of_week=1, exercise_id=2, sets=3, reps=10, exercise_name="Plank"
    )
    plan = dict(plan_weeks=[dict(workouts=[row])])
    dal = SimpleNamespace(
        get_exercise_performance_metadata=lambda ids: {2: rule},
        generation_equipment=lambda profile: (
            4,
            {str(identity): dict(kind="none", generation_seconds=duration)},
        ),
    )
    prepare_generated(plan, dal, 12)
    assert row["reps"] is None
    assert validate_target(row["details"], 3, None, None, None) == rule
    session = normalize_weekly_plan_row(
        row,
        source_position=0,
        workout_display_order=lambda **kw: 1,
        stretch_session_type="stretch_routine",
    )
    text = render_session_text(session)
    assert f"3 x {duration} s" in text and "kg" not in text and "reps" not in text
    assert not calibrate_plan_week([row], lift_history={"2": [{"weight": 70}]}).updates
    with pytest.raises(PrescriptionValidationError):
        validate_target(row["details"], 3, 10, 0, None)
    with pytest.raises(PrescriptionValidationError):
        validate_target(row["details"], 3, None, 1, None)


@pytest.mark.parametrize(
    "laterality,interpretation,count",
    [
        ("bilateral", "total", 1),
        ("alternating", "total", 1),
        ("unilateral", "total", 1),
        ("alternating", "per_side", 1),
        ("unilateral", "per_side", 2),
    ],
)
def test_physical_entries_only_multiply_logical_plans(
    laterality, interpretation, count
):
    rule = dict(laterality=laterality, repetition_interpretation=interpretation)
    assert len(sides(rule)) == count
    row = dict(
        exercise_id=1,
        sets=3,
        reps=7,
        target_weight_kg=10,
        weight_kg=10,
        details=dict(performance=rule),
    )
    assert (
        muscle_volume([row], {1: {1: 1}}, planned=True)[0]["target_volume_kg"]
        == 210 * count
    )
    assert (
        muscle_volume([row] * 3 * count, {1: {1: 1}})[0]["actual_volume_kg"]
        == 210 * count
    )
