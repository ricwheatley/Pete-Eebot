"""R4B keeps historical facts and recovery warnings independent of programming."""

from datetime import date, timedelta
from importlib.util import find_spec
from pathlib import Path
import re
from types import SimpleNamespace

import pytest

from pete_e.application.api_services import MetricsService
from pete_e.application.orchestrator import Orchestrator
from pete_e.application.validation_service import ValidationService
from pete_e.domain import running_planner, schedule_rules
from pete_e.domain.entities import Exercise, Week, Workout
from pete_e.domain.morning_coach import morning_training_guidance
from pete_e.domain.unified_load_coordinator import UnifiedLoadCoordinator
from pete_e.infrastructure.postgres_dal import PostgresDal
from pete_e.infrastructure.wger_evidence_repository import (
    PostgresWgerEvidenceRepository,
)

pytestmark = pytest.mark.contract


def test_calibration_and_routine_generation_are_absent():
    for module in (
        "pete_e.domain.plan_factory",
        "pete_e.domain.progression",
        "pete_e.application.progression_service",
        "pete_e.application.workflows.weekly_calibration",
    ):
        assert find_spec(module) is None
    for service, removed in (
        (Orchestrator, {"run_weekly_calibration", "weekly_calibration_workflow"}),
        (
            PostgresDal,
            {
                "get_assistance_candidates_for",
                "get_core_candidates",
                "update_workout_targets",
                "apply_plan_adjustment",
                "persist_wger_calibration",
            },
        ),
        (PostgresWgerEvidenceRepository, {"save_calibration"}),
        (ValidationService, {"apply_adjustment", "validate_and_adjust_plan"}),
        (
            UnifiedLoadCoordinator,
            {"generate_candidates", "apply_constraints", "finalize_week"},
        ),
        (
            running_planner,
            {
                "RunningPlanner",
                "build_running_plan_profile",
                "assess_morning_run_adjustment",
            },
        ),
        (
            schedule_rules,
            {"get_main_set_scheme", "long_run_details", "stretch_routine_for_day"},
        ),
    ):
        assert removed.isdisjoint(dir(service))
    for entity in (Exercise, Workout, Week):
        assert not hasattr(entity, "apply_progression")


def test_no_runtime_target_updates_or_adjustment_ledger_writes():
    root = Path(__file__).resolve().parents[1]
    # The low-level importer still supports synthetic historical fixtures.
    # Runtime code must never call either plan save method.
    write = re.compile(
        r"\.save_full_plan(?:_for_profile)?\b|"
        r"\b(?:UPDATE|DELETE\s+FROM|MERGE\s+INTO|TRUNCATE(?:\s+TABLE)?)\s+"
        r'(?:"?public"?\.)?"?training_plan_workouts\b|'
        r"\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM|MERGE\s+INTO|TRUNCATE(?:\s+TABLE)?)\s+"
        r'(?:"?public"?\.)?"?plan_readiness_adjustments\b',
        re.I,
    )
    assert not [
        path.relative_to(root)
        for package in ("pete_e", "scripts")
        for path in (root / package).rglob("*.py")
        if write.search(path.read_text(encoding="utf-8"))
    ]


@pytest.mark.parametrize("week", [1, 4, 8])
def test_legacy_calendar_is_never_a_phase_decision(week):
    start = date(2026, 9, 7)
    day = start + timedelta(weeks=week - 1)
    plan = dict(id=3, start_date=start, weeks=8, profile_id=12)
    service = MetricsService(SimpleNamespace(get_active_plan=lambda: plan))
    context = service.plan_context(day.isoformat())
    assert context["current_week_number"] == week
    assert context["active_plan"]["id"] == 3
    assert "profile_id" not in context["active_plan"]
    assert context["strength_phase"] is None
    assert context["next_deload_week_number"] is None
    assert context["deload_due"] is False
    state = service._derive_coach_state(day, [], {}, dict(context, deload_due=True))
    assert state["summary"]["deload_due"] is False


def test_measured_run_spike_warns_without_a_replacement_session():
    day = date(2026, 9, 7)
    runs = [
        dict(workout_date=day - timedelta(days=offset), total_distance_km=km)
        for offset, km in [
            (25, 5),
            (17, 5),
            (9, 5),
            (2, 10),
            (1, float("inf")),
            (-1, 50),
        ]
    ]
    load = running_planner.summarise_running_load(runs, as_of=day - timedelta(days=1))
    assert (load.runs_28d, load.days_since_last_run) == (4, 1)
    assert (load.last_7d_km, load.prior_21d_weekly_km) == (10, 5)
    args = dict(action_date=day, health_metrics=[], recent_runs=runs)
    assert morning_training_guidance(**args, plan_rows=[]) is None
    advice = morning_training_guidance(
        **args, plan_rows=[dict(exercise_name="Running", is_cardio=True)]
    )
    assert advice.should_adjust and advice.severity == "mild"
    assert "run load jumped" in advice.message
    assert "10.0 km" in advice.message and "5.0 km/week" in advice.message
    assert "replace" not in advice.message and "minutes" not in advice.message
    assert not hasattr(advice, "training_adjustment")


def test_severe_recovery_warning_does_not_recalculate_strength_load():
    day = date(2026, 9, 7)
    history = [
        dict(
            date=day - timedelta(days=age),
            hr_resting=90 if age <= 7 else 50,
            sleep_total_minutes=450,
        )
        for age in range(1, 181)
    ]
    row = dict(
        exercise_name="Bench", exercise_id=73, target_weight_kg=70, sets=4, reps=5
    )
    before = row.copy()
    advice = morning_training_guidance(
        health_metrics=history, recent_runs=[], action_date=day, plan_rows=[row]
    )
    assert advice.should_adjust and advice.severity == "severe"
    assert advice.reasons and "avoid intense effort" in advice.message
    assert "kg" not in advice.message and "sets" not in advice.message
    assert row == before
