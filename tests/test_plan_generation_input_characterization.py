"""Characterize the legacy inputs and outputs at the PlanService boundary."""

from __future__ import annotations

from copy import deepcopy
from datetime import date, timedelta
from typing import Any

import pytest

from pete_e.application.plan_generation_context import (
    LegacyPlanGenerationContextAssembler,
)
from pete_e.application.running_goal import RunningGoalResolver
from pete_e.application.services import PlanService
from pete_e.config import settings
from pete_e.domain import schedule_rules
from pete_e.domain.plan_factory import PlanFactory
from pete_e.domain.profile import UserProfile
from pete_e.domain.repositories import PlanRepository
from pete_e.domain.running_planner import (
    RunningGoal,
    RunningPlanner,
    build_running_plan_profile,
)
from pete_e.infrastructure.mappers import PlanMapper


START_DATE = date(2026, 1, 5)
TRAINING_MAXES = {
    "squat": 180.0,
    "bench": 120.0,
    "deadlift": 220.0,
    "ohp": 70.0,
}
HEALTH_OBSERVATIONS = [
    {
        "date": date(2026, 1, 4),
        "hr_resting": 52.0,
        "sleep_total_minutes": 450.0,
    }
]
RUNNING_OBSERVATIONS = [
    {
        "date": date(2026, 1, 3),
        "distance_km": 7.5,
        "duration_sec": 2700.0,
    }
]


class CharacterizationDal(PlanRepository):
    def __init__(self) -> None:
        self.saved_plan: dict[str, Any] | None = None
        self.input_calls: list[tuple[Any, ...]] = []

    def get_latest_training_maxes(self) -> dict[str, float]:
        self.input_calls.append(("training_maxes",))
        return dict(TRAINING_MAXES)

    def get_health_history_for_profile(
        self,
        profile_id: int | None,
        start_date: date,
        end_date: date,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        self.input_calls.append(("profile_health", profile_id, start_date, end_date))
        return [dict(item) for item in HEALTH_OBSERVATIONS]

    def get_historical_metrics(self, days: int) -> list[dict[str, Any]]:
        raise AssertionError("plan generation must not query global health")

    def get_recent_running_workouts_for_profile(
        self,
        profile_id: int | None,
        *,
        days: int,
        end_date: date,
    ) -> list[dict[str, Any]]:
        self.input_calls.append(("profile_running", profile_id, days, end_date))
        return [dict(item) for item in RUNNING_OBSERVATIONS]

    def get_recent_running_workouts(self, **_kwargs: Any):  # pragma: no cover - guard
        raise AssertionError("plan generation must not query global running")

    def get_assistance_pool_for(self, main_lift_id: int) -> list[int]:
        return {
            schedule_rules.SQUAT_ID: [201, 202],
            schedule_rules.BENCH_ID: [301, 302],
            schedule_rules.OHP_ID: [401, 402],
            schedule_rules.DEADLIFT_ID: [501, 502],
        }.get(main_lift_id, [])

    def get_core_pool_ids(self) -> list[int]:
        return [900, 901]

    def save_full_plan_for_profile(self, profile_id, plan_dict):
        assert profile_id == 91
        self.saved_plan = plan_dict
        return 73

    def save_full_plan(self, plan_dict: dict[str, Any]) -> int:
        self.saved_plan = plan_dict
        return 73


def _configure_running_goal(monkeypatch: pytest.MonkeyPatch) -> RunningGoal:
    monkeypatch.setattr(settings, "RUNNING_TARGET_RACE", "half_marathon")
    monkeypatch.setattr(settings, "RUNNING_RACE_DATE", date(2026, 10, 4))
    monkeypatch.setattr(settings, "RUNNING_TARGET_TIME", "01:50:00")
    monkeypatch.setattr(settings, "RUNNING_WEIGHT_LOSS_TARGET_KG", 8.0)
    return RunningGoal(
        target_race="half_marathon",
        race_date=date(2026, 10, 4),
        target_time="01:50:00",
        weight_loss_target_kg=8.0,
    )


def _persistence_payload(plan_dict: dict[str, Any]) -> dict[str, Any]:
    mapper = PlanMapper()
    return mapper.to_persistence_payload(mapper.from_dict(plan_dict))


def _without_context_provenance(payload: dict[str, Any]) -> dict[str, Any]:
    comparable = deepcopy(payload)
    metadata = comparable.get("metadata")
    if isinstance(metadata, dict):
        metadata.pop("plan_generation_context", None)
        if not metadata:
            comparable.pop("metadata")
    return comparable


def test_normal_generation_matches_direct_legacy_factory_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    running_goal = _configure_running_goal(monkeypatch)
    monkeypatch.setattr("random.sample", lambda population, k: population[:k])

    expected_dal = CharacterizationDal()
    expected = _persistence_payload(
        PlanFactory(expected_dal).create_unified_531_block_plan(
            START_DATE,
            dict(TRAINING_MAXES),
            running_goal=running_goal,
            health_metrics=[dict(item) for item in HEALTH_OBSERVATIONS],
            recent_runs=[dict(item) for item in RUNNING_OBSERVATIONS],
        )
    )

    actual_dal = CharacterizationDal()
    assert PlanService(actual_dal).create_and_persist_531_block(START_DATE) == 73

    assert actual_dal.input_calls == [
        ("training_maxes",),
        ("profile_health", None, date(2025, 7, 3), date(2026, 1, 4)),
        ("profile_running", None, 180, date(2026, 1, 4)),
    ]
    assert actual_dal.saved_plan is not None
    actual = _without_context_provenance(actual_dal.saved_plan)
    trace = actual["metadata"].pop("plan_decision_trace")
    expected["metadata"].pop("plan_decision_trace")
    assert trace["1"][0]["payload"]["run_minutes"] == 45
    assert actual == expected


def test_strength_test_generation_matches_direct_legacy_factory_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    running_goal = _configure_running_goal(monkeypatch)

    expected_dal = CharacterizationDal()
    expected = _persistence_payload(
        PlanFactory(expected_dal).create_strength_test_plan(
            START_DATE,
            dict(TRAINING_MAXES),
            running_goal=running_goal,
            health_metrics=[dict(item) for item in HEALTH_OBSERVATIONS],
            recent_runs=[dict(item) for item in RUNNING_OBSERVATIONS],
        )
    )

    actual_dal = CharacterizationDal()
    assert (
        PlanService(actual_dal).create_and_persist_strength_test_week(START_DATE) == 73
    )

    assert actual_dal.input_calls == [
        ("training_maxes",),
        ("profile_health", None, date(2025, 7, 3), date(2026, 1, 4)),
        ("profile_running", None, 180, date(2026, 1, 4)),
    ]
    assert actual_dal.saved_plan is not None
    assert _without_context_provenance(actual_dal.saved_plan) == expected


def test_running_phase_remains_goal_date_driven() -> None:
    recent_runs = [
        {
            "date": START_DATE.replace(day=3) - timedelta(days=offset * 3),
            "distance_km": 16.0,
        }
        for offset in range(12)
    ]

    profile = build_running_plan_profile(
        plan_start_date=START_DATE,
        goal=RunningGoal(race_date=date(2026, 4, 5)),
        recent_runs=recent_runs,
    )

    assert profile.phase == "marathon_specific"


def test_running_decisions_remain_deterministic_for_equivalent_scoped_inputs() -> None:
    recent_runs = [
        {
            "workout_id": f"run-{offset}",
            "workout_date": START_DATE - timedelta(days=2 + offset * 3),
            "total_distance_km": 16.0,
            "duration_sec": 5400.0,
            "pace_min_per_km": 5.625,
        }
        for offset in range(12)
    ]
    goal = RunningGoal(
        target_race="marathon",
        race_date=date(2026, 4, 5),
        target_time="03:30:00",
    )

    first = build_running_plan_profile(
        plan_start_date=START_DATE,
        goal=goal,
        recent_runs=recent_runs,
    )
    second = build_running_plan_profile(
        plan_start_date=START_DATE,
        goal=goal,
        recent_runs=deepcopy(recent_runs),
    )
    first_sessions = RunningPlanner().build_week_sessions(
        week_number=1,
        goal=goal,
        recent_runs=recent_runs,
        plan_start_date=START_DATE,
    )
    second_sessions = RunningPlanner().build_week_sessions(
        week_number=1,
        goal=goal,
        recent_runs=deepcopy(recent_runs),
        plan_start_date=START_DATE,
    )

    assert first == second
    assert first.phase == "marathon_specific"
    assert first.sessions_per_week == 5
    assert first.include_quality is True
    assert first.easy_speed_kph == 8.8
    assert first.long_run_speed_kph == 8.6
    assert first.long_run_start_km == 18
    assert first_sessions == second_sessions
    assert any(item["comment"] == "Quality run" for item in first_sessions)
    long_run = next(item for item in first_sessions if item["comment"] == "Long run")
    assert long_run["details"]["steps"][0]["distance_km"] == 18


def test_persisted_goal_changes_only_the_factory_input_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("random.sample", lambda population, k: population[:k])
    persisted_goal = RunningGoal(
        target_race="10k",
        race_date=date(2026, 3, 15),
        target_time="00:45:00",
        weight_loss_target_kg=None,
    )

    class ProfileSource:
        def get_profile_by_id(self, profile_id):
            assert profile_id == 91
            return self.get_default_profile()

        def get_default_profile(self) -> UserProfile:
            return UserProfile(id=91, slug="persisted-runner", display_name="Runner", is_default=True)

    class GoalRepository:
        def get_for_profile(self, profile_id: int) -> RunningGoal | None:
            assert profile_id == 91
            return persisted_goal

    expected_dal = CharacterizationDal()
    expected = _persistence_payload(
        PlanFactory(expected_dal).create_unified_531_block_plan(
            START_DATE,
            dict(TRAINING_MAXES),
            profile_id=91,
            running_goal=persisted_goal,
            health_metrics=[dict(item) for item in HEALTH_OBSERVATIONS],
            recent_runs=[dict(item) for item in RUNNING_OBSERVATIONS],
        )
    )

    actual_dal = CharacterizationDal()
    actual_dal.get_latest_training_maxes_for_profile = lambda profile_id: dict(
        TRAINING_MAXES
    )
    assembler = LegacyPlanGenerationContextAssembler(
        data_source=actual_dal,
        settings_source=settings,
        profile_source=ProfileSource(),
        running_goal_resolver=RunningGoalResolver(
            settings_source=settings,
            repository=GoalRepository(),
        ),
    )

    assert (
        PlanService(
            actual_dal, context_assembler=assembler
        ).create_and_persist_531_block(START_DATE, managed_profile_id=91)
        == 73
    )
    assert actual_dal.saved_plan is not None
    actual = _without_context_provenance(actual_dal.saved_plan)
    trace = actual["metadata"].pop("plan_decision_trace")
    expected["metadata"].pop("plan_decision_trace")
    assert trace["1"][0]["payload"]["run_minutes"] == 45
    assert actual == expected
