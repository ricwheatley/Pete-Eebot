from __future__ import annotations

from datetime import date
from types import SimpleNamespace

from pete_e.application.orchestrator import Orchestrator
from tests.di_utils import build_stub_container


class DummyDal:
    def get_active_plan(self):
        return {"start_date": date(2024, 1, 1), "weeks": 4}
        """Perform get active plan."""

    def close(self):  # pragma: no cover
        pass
        """Perform close."""
    """Represent DummyDal."""


class StubValidationService:
    def __init__(self):
        self.calls: list[date] = []
        self.profile_calls: list[tuple[int, date]] = []
        self.applied: list[object] = []
        """Initialize this object."""

    def assess_plan(self, week_start: date):
        self.calls.append(week_start)
        return SimpleNamespace(explanation="ok", needs_backoff=False)
        """Perform assess plan."""

    def apply_adjustment(self, decision):
        self.applied.append(decision)
        return decision
        """Perform apply adjustment."""

    def assess_plan_for_profile(self, profile_id: int, week_start: date):
        self.profile_calls.append((profile_id, week_start))
        return SimpleNamespace(explanation="profile ok", needs_backoff=False)

    def validate_and_adjust_plan(self, week_start: date):  # pragma: no cover
        raise AssertionError("weekly calibration must use explicit assess/apply operations")
    """Represent StubValidationService."""


def build_orchestrator(validation_service: StubValidationService | None = None):
    validation_service = validation_service or StubValidationService()
    container = build_stub_container(
        dal=DummyDal(),
        wger_client=SimpleNamespace(),
        plan_service=SimpleNamespace(create_next_plan_for_cycle=lambda start_date: 0),
        export_service=SimpleNamespace(
            export_plan_week=lambda plan_id, week_number, start_date, force_overwrite=True, validation_decision=None: None
        ),
    )
    return Orchestrator(container=container, validation_service=validation_service)
    """Perform build orchestrator."""


def test_run_weekly_calibration_uses_next_monday(monkeypatch):
    validation_service = StubValidationService()
    orch = build_orchestrator(validation_service)
    orch.run_weekly_calibration(reference_date=date(2024, 3, 6))  # Wednesday

    assert validation_service.calls == [date(2024, 3, 11)]
    assert len(validation_service.applied) == 1
    """Perform test run weekly calibration uses next monday."""


def test_run_weekly_calibration_uses_exact_managed_profile() -> None:
    validation_service = StubValidationService()
    orch = build_orchestrator(validation_service)

    orch.run_weekly_calibration(
        reference_date=date(2024, 3, 6),
        profile_id=41,
    )

    assert validation_service.profile_calls == [(41, date(2024, 3, 11))]
    assert validation_service.calls == []
    assert len(validation_service.applied) == 1
