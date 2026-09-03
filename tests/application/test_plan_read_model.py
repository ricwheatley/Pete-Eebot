from __future__ import annotations

from datetime import date

import pytest

from pete_e.application.api_services import PlanService
from pete_e.application.exceptions import DataAccessError, NotFoundError
from pete_e.application.plan_read_model import PlanReadModel


class StubDal:
    def get_plan_for_day(self, target_date: date):
        return ["exercise_name", "sets"], [["Squat", 5], {"exercise_name": "Run", "sets": None}]

    def get_plan_for_week(self, start_date: date):
        return ["day", "exercise_name"], [["Mon", "Bench"]]

    def get_plan_for_day_for_profile(self, profile_id: int, target_date: date):
        assert profile_id == 41
        return ["exercise_name", "sets"], [["Profile Squat", 3]]

    def get_plan_for_week_for_profile(self, profile_id: int, start_date: date):
        assert profile_id == 41
        return ["day", "exercise_name"], [["Mon", "Profile Bench"]]

    def get_plan_decision_trace(self, plan_id: int, week_number: int):
        assert plan_id == 9
        assert week_number == 2
        return [{"week_number": 2, "stage": "constraint_heavy_strength_run_quality", "reason_code": "constraint_applied"}]

    def get_plan_decision_trace_for_profile(
        self,
        profile_id: int | None,
        plan_id: int,
        week_number: int,
    ):
        assert profile_id == 41
        assert plan_id == 9
        assert week_number == 2
        return []


def test_plan_for_day_normalizes_rows_to_records() -> None:
    payload = PlanReadModel(StubDal()).plan_for_day(date(2024, 2, 2))

    assert payload["columns"] == ["exercise_name", "sets"]
    assert payload["rows"] == [
        {"exercise_name": "Squat", "sets": 5},
        {"exercise_name": "Run", "sets": None},
    ]


def test_plan_for_week_normalizes_sequence_rows() -> None:
    payload = PlanReadModel(StubDal()).plan_for_week(date(2024, 2, 5))

    assert payload["rows"] == [{"day": "Mon", "exercise_name": "Bench"}]


def test_profile_day_and_week_reads_use_the_explicit_profile_operations() -> None:
    reader = PlanReadModel(StubDal())

    day = reader.plan_for_day(date(2024, 2, 5), profile_id=41)
    week = reader.plan_for_week(date(2024, 2, 5), profile_id=41)

    assert day["rows"] == [{"exercise_name": "Profile Squat", "sets": 3}]
    assert week["rows"] == [{"day": "Mon", "exercise_name": "Profile Bench"}]


def test_load_day_context_returns_normalized_rows() -> None:
    rows = PlanReadModel(StubDal()).load_day_context(date(2024, 2, 2))

    assert rows[0]["exercise_name"] == "Squat"


def test_decision_trace_for_week_reads_persisted_trace() -> None:
    payload = PlanReadModel(StubDal()).decision_trace_for_week(plan_id=9, week_number=2)
    assert payload["plan_id"] == 9
    assert payload["week_number"] == 2
    assert payload["trace"][0]["stage"] == "constraint_heavy_strength_run_quality"


def test_profile_decision_trace_preserves_an_authorized_empty_trace() -> None:
    payload = PlanReadModel(StubDal()).decision_trace_for_profile(
        profile_id=41,
        plan_id=9,
        week_number=2,
    )

    assert payload == {"plan_id": 9, "week_number": 2, "trace": []}


def test_profile_decision_trace_distinguishes_ownership_failure_from_empty_trace() -> None:
    class DeniedDal:
        def get_plan_decision_trace_for_profile(self, profile_id, plan_id, week_number):
            return None

    assert (
        PlanReadModel(DeniedDal()).decision_trace_for_profile(
            profile_id=41,
            plan_id=9,
            week_number=2,
        )
        is None
    )


def test_api_plan_service_maps_missing_and_unauthorized_plans_to_one_error() -> None:
    class DeniedDal:
        def get_plan_decision_trace_for_profile(self, profile_id, plan_id, week_number):
            return None

    with pytest.raises(NotFoundError) as exc:
        PlanService(DeniedDal()).decision_trace_for_profile(
            profile_id=41,
            plan_id=9,
            week_number=2,
        )

    assert (exc.value.http_status, exc.value.code, exc.value.message) == (
        404,
        "plan_not_found",
        "Plan not found.",
    )


def test_api_plan_service_fails_safely_when_profile_authorization_is_unavailable() -> None:
    with pytest.raises(DataAccessError):
        PlanService(object()).decision_trace_for_profile(
            profile_id=41,
            plan_id=9,
            week_number=2,
        )


def test_trusted_legacy_trace_method_signature_and_behavior_remain_unchanged() -> None:
    payload = PlanService(StubDal()).decision_trace(plan_id=9, week_number=2)

    assert payload["trace"][0]["stage"] == "constraint_heavy_strength_run_quality"
