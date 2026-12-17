from datetime import date

from pete_e.config import settings
from pete_e.domain.entities import (
    Exercise,
    Plan,
    Week,
    Workout,
    compute_recovery_flag,
)


def test_plan_muscle_totals_accumulates_sets() -> None:
    upper = Exercise(id=1, name="Bench", sets=5, reps=5, muscle_group="upper_push")
    lower = Exercise(id=2, name="Deadlift", sets=3, reps=5, muscle_group="lower")
    week = Week(
        week_number=1,
        workouts=[
            Workout(id=1, day_of_week=1, exercise=upper),
            Workout(id=2, day_of_week=2, exercise=lower),
        ],
    )
    plan = Plan(start_date=date.today(), weeks=[week])

    totals = plan.muscle_totals(required_groups=("upper_push", "upper_pull", "lower"))

    assert totals["upper_push"] == 5
    assert totals["lower"] == 3
    assert totals["upper_pull"] == 0
    """Perform test plan muscle totals accumulates sets."""


def test_compute_recovery_flag_detects_poor_recovery() -> None:
    baseline = [
        {"hr_resting": 50, "sleep_asleep_minutes": 400}
        for _ in range(settings.BASELINE_DAYS)
    ]
    recent = [
        {"hr_resting": 60, "sleep_asleep_minutes": 300}
        for _ in range(7)
    ]

    assert not compute_recovery_flag(recent, baseline)
    """Perform test compute recovery flag detects poor recovery."""
