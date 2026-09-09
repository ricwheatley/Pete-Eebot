from __future__ import annotations

from dataclasses import dataclass
from contextlib import contextmanager
from types import SimpleNamespace
from datetime import date, timedelta
from typing import Any, Dict, List

import pytest

from pete_e.application.progression_service import ProgressionService
from pete_e.domain.progression import PlanProgressionDecision, WorkoutProgression
from pete_e.domain.profile import UserProfile


@dataclass
class StubDal:
    plan_rows: List[Dict[str, Any]]
    lift_history: Dict[str, List[Dict[str, Any]]]
    recent_metrics: List[Dict[str, Any]]
    baseline_metrics: List[Dict[str, Any]]

    def __post_init__(self) -> None:
        self.updated_targets: List[List[Dict[str, Any]]] = []
        self.refresh_calls: int = 0
        self.loaded_ids: List[List[int]] = []
        """Implement the `__post_init__` dunder method behavior."""

    def get_plan_week_rows(
        self, plan_id: int, week_number: int
    ) -> List[Dict[str, Any]]:  # noqa: ARG002
        return list(self.plan_rows)
        """Perform get plan week."""

    def load_lift_log(self, exercise_ids: List[int]) -> Dict[str, Any]:
        self.loaded_ids.append(list(exercise_ids))
        return self.lift_history
        """Perform load lift log."""

    def get_historical_metrics(self, days: int) -> List[Dict[str, Any]]:
        if days == 7:
            return self.recent_metrics
        return self.baseline_metrics
        """Perform get historical metrics."""

    def update_workout_targets(self, updates: List[Dict[str, Any]]) -> None:
        self.updated_targets.append(updates)
        """Perform update workout targets."""

    def refresh_plan_view(self) -> None:
        self.refresh_calls += 1
        """Perform refresh plan view."""

    """Represent StubDal."""


def _make_plan_rows() -> List[Dict[str, Any]]:
    return [
        {
            "id": 2001,
            "plan_profile_id": None,
            "exercise_id": 501,
            "day_of_week": 1,
            "sets": 5,
            "reps": 5,
            "rir": 1,
            "target_weight_kg": 100.0,
            "exercise_name": "Back Squat",
            "is_cardio": False,
        }
    ]
    """Perform make plan rows."""


def test_calibrate_plan_week_fetches_and_persists(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plan_rows = _make_plan_rows()
    lift_history = {"501": [{"weight": 100.0, "rir": 1.0} for _ in range(4)]}
    metrics_recent = [
        {"hr_resting": 50.0, "sleep_asleep_minutes": 420.0} for _ in range(7)
    ]
    metrics_baseline = [
        {"hr_resting": 50.0, "sleep_asleep_minutes": 420.0} for _ in range(28)
    ]

    dal = StubDal(plan_rows, lift_history, metrics_recent, metrics_baseline)

    captured: Dict[str, Any] = {}

    def fake_calibrate(rows, *, lift_history, recent_metrics, baseline_metrics):
        captured.update(
            {
                "rows": rows,
                "lift_history": lift_history,
                "recent_metrics": recent_metrics,
                "baseline_metrics": baseline_metrics,
            }
        )
        return PlanProgressionDecision(
            notes=["ok"],
            updates=[
                WorkoutProgression(
                    workout_id=2001,
                    exercise_id=501,
                    name="Back Squat",
                    before=100.0,
                    after=105.0,
                )
            ],
            persisted=False,
        )
        """Perform fake calibrate."""

    monkeypatch.setattr(
        "pete_e.application.progression_service.calibrate_plan_week",
        fake_calibrate,
    )

    service = ProgressionService(dal)
    decision = service.calibrate_plan_week(plan_id=10, week_number=1)

    assert captured["rows"] == plan_rows
    assert captured["lift_history"] == lift_history
    assert captured["recent_metrics"] == metrics_recent
    assert captured["baseline_metrics"] == metrics_baseline
    assert dal.loaded_ids == [[501]]
    assert dal.updated_targets and dal.updated_targets[0][0]["workout_id"] == 2001
    assert dal.refresh_calls == 1
    assert decision.persisted is True
    """Perform test calibrate plan week fetches and persists."""


def test_calibrate_plan_week_can_skip_persistence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dal = StubDal(
        _make_plan_rows(),
        lift_history={},
        recent_metrics=[],
        baseline_metrics=[],
    )

    monkeypatch.setattr(
        "pete_e.application.progression_service.calibrate_plan_week",
        lambda *args, **kwargs: PlanProgressionDecision(
            notes=[], updates=[], persisted=False
        ),
    )

    service = ProgressionService(dal)
    decision = service.calibrate_plan_week(plan_id=5, week_number=2, persist=False)

    assert decision.persisted is False
    assert not dal.updated_targets
    assert dal.refresh_calls == 0
    """Perform test calibrate plan week can skip persistence."""


def test_profile_owned_calibration_uses_plan_owner_health_and_scoped_lift_log(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    week_start = date(2026, 9, 7)
    plan_rows = [
        {
            **_make_plan_rows()[0],
            "plan_profile_id": 41,
            "week_start": week_start,
        }
    ]

    class ScopedDal(StubDal):
        def __post_init__(self) -> None:
            super().__post_init__()
            self.health_calls: list[tuple[int | None, date, date]] = []

        def load_lift_log(self, *args, **kwargs):
            raise AssertionError("owned calibration must not read global lift history")

        @contextmanager
        def wger_evidence_for_plan(
            self, plan_id, *, exercise_ids, start_date, end_date
        ):
            assert plan_id == 10 and exercise_ids == [501]
            assert start_date is None and end_date == week_start - timedelta(days=1)
            yield SimpleNamespace(
                binding=SimpleNamespace(profile_id=41),
                status="available",
                days=[],
                lift_history=lambda: self.lift_history,
            )

        def get_historical_metrics(self, days: int):  # pragma: no cover - guard
            raise AssertionError("profile calibration must not query global health")

        def get_health_history_for_profile(
            self,
            profile_id: int | None,
            start_date: date,
            end_date: date,
            **kwargs: Any,
        ) -> list[dict[str, Any]]:
            self.health_calls.append((profile_id, start_date, end_date))
            return [
                {
                    "date": end_date - timedelta(days=offset),
                    "hr_resting": 50.0,
                    "sleep_asleep_minutes": 420.0,
                    "health_owner": profile_id,
                }
                for offset in range(28)
                if start_date <= end_date - timedelta(days=offset)
            ]

    class ProfileSource:
        def get_profile_by_id(self, profile_id: int) -> UserProfile | None:
            if profile_id != 41:
                return None
            return UserProfile(
                id=41,
                slug="plan-owner",
                display_name="Plan owner",
                is_default=False,
            )

    dal = ScopedDal(
        plan_rows,
        {"501": [{"weight_kg": 100.0, "rir": 1.0}]},
        [],
        [],
    )
    captured: Dict[str, Any] = {}

    def fake_calibrate(rows, *, lift_history, recent_metrics, baseline_metrics):
        captured.update(
            {
                "lift_history": lift_history,
                "recent_metrics": recent_metrics,
                "baseline_metrics": baseline_metrics,
            }
        )
        return PlanProgressionDecision(notes=[], updates=[], persisted=False)

    monkeypatch.setattr(
        "pete_e.application.progression_service.calibrate_plan_week",
        fake_calibrate,
    )

    ProgressionService(dal, profile_source=ProfileSource()).calibrate_plan_week(
        plan_id=10,
        week_number=1,
        persist=False,
    )

    assert captured["lift_history"]["501"][0]["weight"] == 100.0
    assert captured["lift_history"]["501"][0]["weight_kg"] == 100.0
    assert {row["health_owner"] for row in captured["recent_metrics"]} == {41}
    assert {row["health_owner"] for row in captured["baseline_metrics"]} == {41}
    assert dal.health_calls
    assert {call[0] for call in dal.health_calls} == {41}
