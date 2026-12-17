from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from pete_e.domain import schedule_rules
from pete_e.domain.plan_factory import PlanFactory
from tests.routine_samples import sample_weeks
from pete_e.domain.repositories import PlanRepository
from pete_e.domain.strength_programme import PETE_531_STRENGTH_TEMPLATE


TRAINING_MAXES = {
    "bench": 120.0,
    "squat": 180.0,
    "ohp": 70.0,
    "deadlift": 220.0,
}


class CandidateRepository(PlanRepository):
    assistance = {
        schedule_rules.BENCH_ID: [101, 102, 103],
        schedule_rules.SQUAT_ID: [201, 202, 203],
        schedule_rules.OHP_ID: [301, 302, 303],
        schedule_rules.DEADLIFT_ID: [401, 402, 403],
    }
    core = [901, 902, 903]

    def get_latest_training_maxes(self):
        return dict(TRAINING_MAXES)

    def save_full_plan(self, plan_dict):  # pragma: no cover - factory-only fake
        return 1

    def get_assistance_pool_for(self, main_lift_id: int):
        return list(self.assistance[main_lift_id])

    def get_core_pool_ids(self):
        return list(self.core)

    def get_exercise_difficulty_cap(self, as_of_date=None):
        return {
            "current_cap": 2,
            "source": "test",
            "evidence": {"available": True},
        }

    def get_assistance_candidates_for(self, main_lift_id: int, *, max_difficulty: int):
        return [
            {"exercise_id": exercise_id, "difficulty": (index % 2) + 1}
            for index, exercise_id in enumerate(self.assistance[main_lift_id])
        ]

    def get_core_candidates(self, *, max_difficulty: int):
        return [
            {"exercise_id": exercise_id, "difficulty": (index % 2) + 1}
            for index, exercise_id in enumerate(self.core)
        ]


def _week_rows(plan: dict[str, Any], week: int) -> list[dict[str, Any]]:
    return list(plan["plan_weeks"][week - 1]["workouts"])


def _episode_exercises_by_day(
    plan: dict[str, Any], week: int
) -> dict[int, tuple[int, ...]]:
    candidate_ids = {
        *CandidateRepository.core,
        *(
            exercise
            for pool in CandidateRepository.assistance.values()
            for exercise in pool
        ),
    }
    grouped: dict[int, list[int]] = {}
    for row in _week_rows(plan, week):
        exercise_id = row.get("exercise_id")
        if exercise_id in candidate_ids:
            grouped.setdefault(int(row["day_of_week"]), []).append(int(exercise_id))
    return {day: tuple(exercises) for day, exercises in grouped.items()}


def _main_lift_rows(plan: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        row
        for week in plan["plan_weeks"]
        for row in week["workouts"]
        if row.get("exercise_id") in schedule_rules.MAIN_LIFT_IDS
    ]


def _running_rows(plan: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        row
        for week in plan["plan_weeks"]
        for row in week["workouts"]
        if row.get("exercise_id")
        in {schedule_rules.TREADMILL_RUN_ID, schedule_rules.OUTDOOR_RUN_ID}
    ]


def test_episode_assignments_are_stable_without_generation_randomness(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory = PlanFactory(CandidateRepository())
    monkeypatch.setattr("random.sample", lambda population, k: population[:k])
    assignments = factory.select_strength_slot_assignments(
        PETE_531_STRENGTH_TEMPLATE,
        as_of_date=date(2026, 9, 7),
    )
    assignment_map = {assignment.slot_key: assignment for assignment in assignments}

    def stale_catalogue(*_args, **_kwargs):
        raise AssertionError("persisted episode slots must not be rechecked")

    monkeypatch.setattr(
        factory.plan_repository,
        "get_assistance_candidates_for",
        stale_catalogue,
    )
    monkeypatch.setattr(
        factory.plan_repository,
        "get_core_candidates",
        stale_catalogue,
    )
    monkeypatch.setattr(
        factory.plan_repository,
        "get_exercise_difficulty_cap",
        stale_catalogue,
    )

    monkeypatch.setattr(
        "random.sample",
        lambda _population, _k: (_ for _ in ()).throw(
            AssertionError("episode-owned generation must not randomize slots")
        ),
    )
    plans = [
        sample_weeks(
            factory,
            date(2026, 9, 14),
            dict(TRAINING_MAXES),
            slot_assignments=assignment_map,
        )
        for _ in range(3)
    ]

    expected = _episode_exercises_by_day(plans[0], 1)
    assert expected
    for plan in plans:
        assert [_episode_exercises_by_day(plan, week) for week in range(1, 5)] == [
            expected,
            expected,
            expected,
            expected,
        ]


def test_episode_layer_preserves_main_strength_and_running_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory = PlanFactory(CandidateRepository())
    monkeypatch.setattr("random.sample", lambda population, k: population[:k])
    assignments = factory.select_strength_slot_assignments(
        PETE_531_STRENGTH_TEMPLATE,
        as_of_date=date(2026, 9, 7),
    )
    legacy = sample_weeks(
        factory,
        date(2026, 9, 14),
        dict(TRAINING_MAXES),
    )
    episode = sample_weeks(
        factory,
        date(2026, 9, 14),
        dict(TRAINING_MAXES),
        slot_assignments={item.slot_key: item for item in assignments},
    )

    assert _main_lift_rows(episode) == _main_lift_rows(legacy)
    assert _running_rows(legacy)
    assert _running_rows(episode) == _running_rows(legacy)


def test_legacy_unassigned_generation_still_resamples_each_week(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0

    def rotating_sample(population, k):
        nonlocal calls
        offset = calls % len(population)
        calls += 1
        rotated = list(population[offset:]) + list(population[:offset])
        return rotated[:k]

    monkeypatch.setattr("random.sample", rotating_sample)
    plan = sample_weeks(
        PlanFactory(CandidateRepository()),
        date(2026, 9, 14),
        dict(TRAINING_MAXES),
    )

    bench_day_choices = [
        _episode_exercises_by_day(plan, week)[1] for week in range(1, 5)
    ]
    assert len(set(bench_day_choices)) > 1


def test_episode_generation_rejects_missing_semantic_assignment() -> None:
    factory = PlanFactory(CandidateRepository())
    assignments = factory.select_strength_slot_assignments(
        PETE_531_STRENGTH_TEMPLATE,
        as_of_date=date(2026, 9, 7),
    )
    assignment_map = {item.slot_key: item for item in assignments}
    assignment_map.pop("bench.core")

    with pytest.raises(ValueError, match="exactly fill"):
        sample_weeks(
            factory,
            date(2026, 9, 14),
            dict(TRAINING_MAXES),
            slot_assignments=assignment_map,
        )


def test_scoped_earned_cap_reaches_factory_and_new_episode_assignments():
    calls = []

    class ScopedRepository(CandidateRepository):
        def get_exercise_difficulty_cap(self, as_of_date=None, *, profile_id=None):
            assert profile_id == 41
            calls.append(profile_id)
            return {
                "current_cap": 4,
                "source": "scoped_reported_completion",
                "evidence": {"available": True},
            }

        def get_assistance_candidates_for(self, main_lift_id, *, max_difficulty):
            assert max_difficulty == 4
            return super().get_assistance_candidates_for(
                main_lift_id, max_difficulty=max_difficulty
            )

        def get_core_candidates(self, *, max_difficulty):
            assert max_difficulty == 4
            return super().get_core_candidates(max_difficulty=max_difficulty)

    factory = PlanFactory(ScopedRepository())
    assignments = factory.select_strength_slot_assignments(
        PETE_531_STRENGTH_TEMPLATE, as_of_date=date(2026, 9, 7), profile_id=41
    )
    assert all(a.difficulty_cap_used == 4 for a in assignments)
    generated = factory.assemble_week(
        date(2026, 9, 7), TRAINING_MAXES, week_num=1, profile_id=41
    )
    assert generated["metadata"]["exercise_difficulty"]["current_cap"] == 4
    assert calls == [41, 41]
