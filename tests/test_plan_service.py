from __future__ import annotations

from datetime import date
from typing import Any, Dict, List

import pytest

from pete_e.domain.plan_factory import PlanFactory
from tests.routine_samples import sample_weeks
from pete_e.domain import schedule_rules
from pete_e.domain.repositories import PlanRepository


class StubPlanRepository(PlanRepository):
    def __init__(self) -> None:
        # map lift id -> assistance exercise ids
        self._assistance: Dict[int, List[int]] = {
            schedule_rules.SQUAT_ID: [201, 202],
            schedule_rules.BENCH_ID: [301, 302],
            schedule_rules.OHP_ID: [401, 402],
            schedule_rules.DEADLIFT_ID: [501, 502],
        }
        self._core = [900, 901]
        """Initialize this object."""

    def get_assistance_pool_for(self, main_lift_id: int) -> List[int]:
        return list(self._assistance.get(main_lift_id, []))
        """Perform get assistance pool for."""

    def get_core_pool_ids(self) -> List[int]:
        return list(self._core)
        """Perform get core pool ids."""

    def get_latest_training_maxes(self) -> Dict[str, float]:
        return _training_maxes()
        """Perform get latest training maxes."""

    def save_full_plan(
        self, plan_dict: Dict[str, Any]
    ) -> int:  # pragma: no cover - unused for factory tests
        self.saved_plan = plan_dict  # type: ignore[attr-defined]
        return 1
        """Perform save full plan."""

    """Represent StubPlanRepository."""


def _training_maxes() -> Dict[str, float]:
    return {
        "squat": 180.0,
        "bench": 120.0,
        "deadlift": 220.0,
        "ohp": 70.0,
    }
    """Perform training maxes."""


def test_plan_factory_computes_expected_targets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = StubPlanRepository()
    factory = PlanFactory(plan_repository=repo)
    tm = _training_maxes()

    # Make random selection deterministic
    monkeypatch.setattr("random.sample", lambda population, k: population[:k])

    plan = sample_weeks(factory, start_date=date(2024, 1, 1), training_maxes=tm)

    assert plan["weeks"] == 4
    first_week = plan["plan_weeks"][0]
    assert first_week["week_number"] == 1

    squat_sets = [
        workout
        for workout in first_week["workouts"]
        if workout["exercise_id"] == schedule_rules.SQUAT_ID
    ]
    top_set = max(squat_sets, key=lambda w: w["percent_1rm"])
    percent = schedule_rules.main_set_summary(1)["percent_1rm"]
    expected_weight = round((tm["squat"] * percent / 100) / 2.5) * 2.5
    assert top_set["target_weight_kg"] == pytest.approx(expected_weight)

    assistance_ids = [
        workout["exercise_id"]
        for workout in first_week["workouts"]
        if workout["exercise_id"] in repo._assistance[schedule_rules.SQUAT_ID]
    ]
    assert assistance_ids  # assistance movements should be present
    """Perform test plan factory computes expected targets."""


def test_plan_factory_records_programmed_difficulty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class MetadataRepo(StubPlanRepository):
        def get_exercise_difficulty_cap(self, *, as_of_date=None) -> Dict[str, Any]:
            return {
                "current_cap": 2,
                "source": "test",
                "evidence": {"available": True},
            }

        def get_assistance_candidates_for(
            self,
            main_lift_id: int,
            *,
            max_difficulty: int,
        ) -> List[Dict[str, int]]:
            return [
                {"exercise_id": self._assistance[main_lift_id][0], "difficulty": 1},
                {"exercise_id": self._assistance[main_lift_id][1], "difficulty": 2},
            ]

        def get_core_candidates(self, *, max_difficulty: int) -> List[Dict[str, int]]:
            return [{"exercise_id": self._core[0], "difficulty": 1}]

    repo = MetadataRepo()
    factory = PlanFactory(plan_repository=repo)
    monkeypatch.setattr("random.sample", lambda population, k: population[:k])

    plan = sample_weeks(
        factory,
        start_date=date(2024, 1, 1),
        training_maxes=_training_maxes(),
    )

    first_week = plan["plan_weeks"][0]
    assistance = [
        item
        for item in first_week["workouts"]
        if item["exercise_id"] in repo._assistance[schedule_rules.SQUAT_ID]
    ]
    assert {item["programmed_difficulty"] for item in assistance} == {1, 2}
    assert plan["metadata"]["exercise_difficulty"]["current_cap"] == 2
    assert (
        plan["metadata"]["exercise_difficulty"]["selection"]["core_candidate_count"]
        == 1
    )
    """Perform test plan factory records programmed difficulty."""
