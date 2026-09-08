from __future__ import annotations

from datetime import date
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest

from pete_e.application.exceptions import ConflictError
from pete_e.application.plan_generation_context import (
    LegacyPlanGenerationContextAssembler,
)
from pete_e.application.services import PlanService
from pete_e.application.strength_test import (
    ManagedStrengthTestContext,
    StrengthTestService,
)
from pete_e.config import settings
from pete_e.domain import schedule_rules
from pete_e.domain.profile import UserProfile


def _expected_tm(weight_kg: float, reps: int) -> float:
    e1rm = weight_kg * (1.0 + reps / 30.0)
    return round((e1rm * 0.90) / 2.5) * 2.5
    """Perform expected tm."""


class StrengthTestDal:
    def __init__(self) -> None:
        self.training_maxes: Dict[str, float] = {
            "bench": 80.0,
            "squat": 140.0,
            "ohp": 55.0,
            "deadlift": 160.0,
        }
        self.saved_plan: Dict[str, Any] = {}
        self.inserted_results: List[Dict[str, Any]] = []
        self.upserted_tms: List[tuple[str, float, date, str]] = []
        self.profile_training_maxes: Dict[int, Dict[str, float]] = {
            41: dict(self.training_maxes),
            42: {
                "bench": 60.0,
                "squat": 100.0,
                "ohp": 40.0,
                "deadlift": 120.0,
            },
        }
        self.profile_results: Dict[tuple[int, int, int, str], Dict[str, Any]] = {}
        self.profile_tm_writes: Dict[tuple[int, str, date], tuple[float, str]] = {}
        self.latest_test_reads = 0
        self.managed_plan_context: Dict[str, Any] = {
            "plan_id": 17,
            "start_date": date(2024, 8, 5),
            "weeks": 1,
            "persisted_week_count": 1,
            "week_number": 1,
            "is_test": True,
            "stage_id": 90,
            "episode_id": 9,
            "stage_ordinal": 0,
            "stage_kind": "assessment",
            "stage_status": "active",
            "plan_profile_id": 41,
            "episode_profile_id": 41,
            "episode_status": "active",
        }
        """Initialize this object."""

    def get_latest_test_week(self) -> Dict[str, Any]:
        self.latest_test_reads += 1
        return {
            "plan_id": 17,
            "week_number": 1,
            "start_date": date(2024, 8, 5),
        }
        """Perform get latest test week."""

    def get_plan_week_rows(self, plan_id: int, week_number: int) -> List[Dict[str, Any]]:
        assert plan_id == 17
        assert week_number == 1
        return [
            {"exercise_id": schedule_rules.BENCH_ID, "day_of_week": 1},
            {"exercise_id": schedule_rules.SQUAT_ID, "day_of_week": 2},
            {"exercise_id": schedule_rules.OHP_ID, "day_of_week": 4},
            {"exercise_id": schedule_rules.DEADLIFT_ID, "day_of_week": 5},
        ]
        """Perform get plan week rows."""

    def load_lift_log(
        self,
        exercise_ids: List[int],
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> Dict[str, Any]:
        assert set(exercise_ids) == set(schedule_rules.TEST_WEEK_LIFT_ORDER)
        assert start_date == date(2024, 8, 5)
        assert end_date == date(2024, 8, 11)
        return {
            str(schedule_rules.BENCH_ID): [
                {"date": date(2024, 8, 5), "reps": 6, "weight_kg": 92.5},
                {"date": date(2024, 8, 10), "reps": 8, "weight_kg": 92.5},
            ],
            str(schedule_rules.SQUAT_ID): [
                {"date": date(2024, 8, 6), "reps": 5, "weight_kg": 140.0},
            ],
            str(schedule_rules.OHP_ID): [
                {"date": date(2024, 8, 8), "reps": 5, "weight_kg": 60.0},
            ],
            str(schedule_rules.DEADLIFT_ID): [
                {"date": date(2024, 8, 9), "reps": 4, "weight_kg": 170.0},
            ],
        }
        """Perform load lift log."""

    @contextmanager
    def wger_evidence_for_plan(self, plan_id, *, exercise_ids, start_date, end_date):
        assert plan_id == 17
        history = self.load_lift_log(exercise_ids, start_date, end_date)
        yield SimpleNamespace(binding=SimpleNamespace(profile_id=41),
                              lift_history=lambda: history,
                              status="available" if history else "empty",
                              end_date=end_date)

    def persist_managed_strength_assessment(self, evidence, *, plan_id, week_number, results):
        for result in results:
            result = {k: v for k, v in result.items() if not k.startswith("input_")}
            self.insert_profile_strength_test_result(profile_id=41, **result)
            self.upsert_profile_training_max(profile_id=41, lift_code=result["lift_code"],
                tm_kg=result["tm_kg"], measured_at=evidence.end_date, source="AMRAP_EPLEY")

    def insert_strength_test_result(self, **kwargs) -> None:
        self.inserted_results.append(kwargs)
        """Perform insert strength test result."""

    def get_strength_assessment_plan_context(self, plan_id: int) -> Dict[str, Any]:
        assert plan_id == 17
        return dict(self.managed_plan_context)

    def insert_profile_strength_test_result(
        self,
        *,
        profile_id: int,
        **kwargs: Any,
    ) -> None:
        key = (
            profile_id,
            kwargs["plan_id"],
            kwargs["week_number"],
            kwargs["lift_code"],
        )
        self.profile_results[key] = {"profile_id": profile_id, **kwargs}

    def upsert_training_max(self, lift_code: str, tm_kg: float, measured_at: date, source: str) -> None:
        self.training_maxes[lift_code] = tm_kg
        self.upserted_tms.append((lift_code, tm_kg, measured_at, source))
        """Perform upsert training max."""

    def upsert_profile_training_max(
        self,
        *,
        profile_id: int,
        lift_code: str,
        tm_kg: float,
        measured_at: date,
        source: str,
    ) -> None:
        self.profile_training_maxes[profile_id][lift_code] = tm_kg
        self.profile_tm_writes[(profile_id, lift_code, measured_at)] = (tm_kg, source)

    def get_latest_training_maxes(self) -> Dict[str, float]:
        return dict(self.training_maxes)
        """Perform get latest training maxes."""

    def get_latest_training_maxes_for_profile(
        self,
        profile_id: int,
    ) -> Dict[str, float]:
        return dict(self.profile_training_maxes[profile_id])

    def get_latest_training_max_sources_for_profile(
        self,
        profile_id: int,
    ) -> Dict[str, str]:
        return {lift_code: "profile" for lift_code in self.profile_training_maxes[profile_id]}

    def get_assistance_pool_for(self, main_lift_id: int) -> List[int]:
        return []
        """Perform get assistance pool for."""

    def get_core_pool_ids(self) -> List[int]:
        return [800]
        """Perform get core pool ids."""

    def save_full_plan(self, plan_dict: Dict[str, Any]) -> int:
        self.saved_plan = plan_dict
        return 42
        """Perform save full plan."""

    def save_full_plan_for_profile(
        self,
        profile_id: int,
        plan_dict: Dict[str, Any],
    ) -> int:
        assert profile_id == 41
        self.saved_plan = plan_dict
        self.saved_plan["persisted_profile_id"] = profile_id
        return 42
    """Represent StrengthTestDal."""


def test_strength_test_service_updates_training_maxes_from_logged_amraps() -> None:
    dal = StrengthTestDal()
    service = StrengthTestService(dal)

    result = service.evaluate_latest_test_week_and_update_tms()

    assert result is not None
    assert result.plan_id == 17
    assert result.lifts_updated == 4

    bench_result = next(item for item in dal.inserted_results if item["lift_code"] == "bench")
    assert bench_result["test_date"] == date(2024, 8, 5)
    assert bench_result["tm_kg"] == pytest.approx(_expected_tm(92.5, 6))
    assert dal.training_maxes["bench"] == pytest.approx(_expected_tm(92.5, 6))
    assert all(source == "AMRAP_EPLEY" for _, _, _, source in dal.upserted_tms)
    """Perform test strength test service updates training maxes from logged amraps."""


def test_create_next_plan_for_cycle_uses_refreshed_training_maxes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("random.sample", lambda population, k: population[:k])

    dal = StrengthTestDal()
    service = PlanService(dal=dal)

    plan_id = service.create_next_plan_for_cycle(start_date=date(2024, 8, 12))

    assert plan_id == 42
    first_week = dal.saved_plan["plan_weeks"][0]
    bench_sets = [
        workout
        for workout in first_week["workouts"]
        if workout["exercise_id"] == schedule_rules.BENCH_ID
    ]
    top_set = max(bench_sets, key=lambda workout: workout["percent_1rm"])

    updated_bench_tm = _expected_tm(92.5, 6)
    expected_target = round((updated_bench_tm * top_set["percent_1rm"] / 100.0) / 2.5) * 2.5

    assert top_set["target_weight_kg"] == pytest.approx(expected_target)
    assert top_set["target_weight_kg"] > 80.0
    """Perform test create next plan for cycle uses refreshed training maxes."""


def test_create_next_plan_without_test_evidence_keeps_stored_training_maxes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("random.sample", lambda population, k: population[:k])

    class MissingEvidenceDal(StrengthTestDal):
        def load_lift_log(self, exercise_ids, start_date=None, end_date=None):
            return {}

    dal = MissingEvidenceDal()
    service = PlanService(dal=dal)

    assert service.create_next_plan_for_cycle(start_date=date(2024, 8, 12)) == 42

    bench_sets = [
        workout
        for workout in dal.saved_plan["plan_weeks"][0]["workouts"]
        if workout["exercise_id"] == schedule_rules.BENCH_ID
    ]
    top_set = max(bench_sets, key=lambda workout: workout["percent_1rm"])
    expected_target = (
        round((80.0 * top_set["percent_1rm"] / 100.0) / 2.5) * 2.5
    )
    assert top_set["target_weight_kg"] == pytest.approx(expected_target)
    assert dal.inserted_results == []
    assert dal.upserted_tms == []


def _managed_context() -> ManagedStrengthTestContext:
    return ManagedStrengthTestContext(
        profile_id=41,
        episode_id=9,
        assessment_stage_id=90,
        assessment_plan_id=17,
    )


def test_managed_evaluation_uses_explicit_plan_and_idempotently_owns_writes() -> None:
    dal = StrengthTestDal()
    service = StrengthTestService(dal)

    first = service.evaluate_managed_test_week_and_update_tms(_managed_context())
    second = service.evaluate_managed_test_week_and_update_tms(_managed_context())

    assert first.profile_id == second.profile_id == 41
    assert first.plan_id == second.plan_id == 17
    assert dal.latest_test_reads == 0
    assert len(dal.profile_results) == 4
    assert len(dal.profile_tm_writes) == 4
    assert {row["profile_id"] for row in dal.profile_results.values()} == {41}
    assert {key[0] for key in dal.profile_tm_writes} == {41}
    assert dal.profile_training_maxes[42]["bench"] == 60.0


def test_managed_assessment_rejects_window_change_before_lease():
    class ChangedWindowDal(StrengthTestDal):
        reads = 0

        def get_strength_assessment_plan_context(self, plan_id):
            self.reads += 1
            result = super().get_strength_assessment_plan_context(plan_id)
            if self.reads > 1:
                result["start_date"] = date(2024, 8, 12)
            return result

    dal = ChangedWindowDal()
    with pytest.raises(ConflictError, match="window changed"):
        StrengthTestService(dal).evaluate_managed_test_week_and_update_tms(_managed_context())
    assert dal.profile_results == {} and dal.profile_tm_writes == {}


@pytest.mark.parametrize(
    ("change", "error_code"),
    [
        ({"episode_profile_id": 42}, "strength_assessment_profile_conflict"),
        ({"plan_profile_id": None}, "strength_assessment_plan_owner_conflict"),
        ({"plan_profile_id": 42}, "strength_assessment_plan_owner_conflict"),
        ({"stage_id": None}, "strength_assessment_plan_unlinked"),
        ({"stage_kind": "531_block"}, "strength_assessment_stage_required"),
        ({"is_test": False}, "strength_assessment_plan_not_test_week"),
    ],
)
def test_managed_evaluation_rejects_wrong_or_unlinked_assessment(
    change: Dict[str, Any],
    error_code: str,
) -> None:
    dal = StrengthTestDal()
    dal.managed_plan_context.update(change)

    with pytest.raises(ConflictError) as raised:
        StrengthTestService(dal).evaluate_managed_test_week_and_update_tms(
            _managed_context()
        )

    assert getattr(raised.value, "code", None) == error_code
    assert dal.profile_results == {}
    assert dal.profile_tm_writes == {}


def test_managed_block_uses_fresh_profile_tms_after_assessment() -> None:
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr("random.sample", lambda population, k: population[:k])

    class ProfileSource:
        def get_default_profile(self) -> UserProfile:
            return UserProfile(
                id=41,
                slug="profile-41",
                display_name="Profile 41",
                is_default=True,
            )

        def get_profile_by_id(self, profile_id: int) -> UserProfile | None:
            return self.get_default_profile() if profile_id == 41 else None

    dal = StrengthTestDal()
    assembler = LegacyPlanGenerationContextAssembler(
        data_source=dal,
        settings_source=settings,
        profile_source=ProfileSource(),
    )
    service = PlanService(dal=dal, context_assembler=assembler)
    try:
        plan_id = service.create_next_plan_for_cycle(
            start_date=date(2024, 8, 12),
            managed_strength_context=_managed_context(),
        )
    finally:
        monkeypatch.undo()

    assert plan_id == 42
    first_week = dal.saved_plan["plan_weeks"][0]
    bench_sets = [
        workout
        for workout in first_week["workouts"]
        if workout["exercise_id"] == schedule_rules.BENCH_ID
    ]
    top_set = max(bench_sets, key=lambda workout: workout["percent_1rm"])
    updated_bench_tm = _expected_tm(92.5, 6)
    expected_target = (
        round((updated_bench_tm * top_set["percent_1rm"] / 100.0) / 2.5)
        * 2.5
    )
    assert top_set["target_weight_kg"] == pytest.approx(expected_target)
    assert dal.inserted_results == []
    assert dal.upserted_tms == []
    assert dal.saved_plan["persisted_profile_id"] == 41


def test_managed_block_without_logs_keeps_effective_profile_tms(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("random.sample", lambda population, k: population[:k])

    class MissingEvidenceDal(StrengthTestDal):
        def load_lift_log(self, exercise_ids, start_date=None, end_date=None):
            return {}

    class ProfileSource:
        def get_default_profile(self) -> UserProfile:
            return UserProfile(
                id=41,
                slug="profile-41",
                display_name="Profile 41",
                is_default=True,
            )

        def get_profile_by_id(self, profile_id: int) -> UserProfile | None:
            return self.get_default_profile() if profile_id == 41 else None

    dal = MissingEvidenceDal()
    assembler = LegacyPlanGenerationContextAssembler(
        data_source=dal,
        settings_source=settings,
        profile_source=ProfileSource(),
    )
    service = PlanService(dal=dal, context_assembler=assembler)

    assert service.create_next_plan_for_cycle(
        start_date=date(2024, 8, 12),
        managed_strength_context=_managed_context(),
    ) == 42
    assert dal.profile_results == {}
    assert dal.profile_tm_writes == {}
    assert dal.profile_training_maxes[41]["bench"] == 80.0
    assert dal.saved_plan["persisted_profile_id"] == 41


def test_managed_block_with_no_effective_tms_keeps_existing_failure_behavior() -> None:
    class NoEvidenceDal(StrengthTestDal):
        def load_lift_log(self, exercise_ids, start_date=None, end_date=None):
            return {}

        def get_latest_training_maxes_for_profile(
            self,
            profile_id: int,
        ) -> Dict[str, float]:
            return {}

        def get_latest_training_max_sources_for_profile(
            self,
            profile_id: int,
        ) -> Dict[str, str]:
            return {}

    class ProfileSource:
        def get_default_profile(self) -> UserProfile:
            return UserProfile(
                id=41,
                slug="profile-41",
                display_name="Profile 41",
                is_default=True,
            )

        def get_profile_by_id(self, profile_id: int) -> UserProfile | None:
            return self.get_default_profile() if profile_id == 41 else None

    dal = NoEvidenceDal()
    assembler = LegacyPlanGenerationContextAssembler(
        data_source=dal,
        settings_source=settings,
        profile_source=ProfileSource(),
    )

    with pytest.raises(ValueError, match="training max"):
        PlanService(dal=dal, context_assembler=assembler).create_next_plan_for_cycle(
            start_date=date(2024, 8, 12),
            managed_strength_context=_managed_context(),
        )
    assert dal.profile_results == {}
    assert dal.profile_tm_writes == {}


def test_managed_context_requires_persisted_positive_identity() -> None:
    with pytest.raises(ValueError, match="profile_id"):
        ManagedStrengthTestContext(
            profile_id=0,
            episode_id=9,
            assessment_stage_id=90,
            assessment_plan_id=17,
        )
