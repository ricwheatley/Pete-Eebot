from __future__ import annotations

from datetime import date
from types import SimpleNamespace

from pete_e.application.orchestrator import Orchestrator
from tests.di_utils import build_stub_container


class PassiveDal:
    def __init__(self) -> None:
        self._active_plan = {"start_date": date(2024, 1, 1), "weeks": 8}
        """Initialize this object."""

    def get_active_plan(self):
        return self._active_plan
        """Perform get active plan."""

    def close(self) -> None:  # pragma: no cover
        pass
        """Perform close."""
    """Represent PassiveDal."""


def build_orchestrator():
    container = build_stub_container(
        dal=PassiveDal(),
        wger_client=SimpleNamespace(),
        plan_service=SimpleNamespace(create_next_plan_for_cycle=lambda start_date: 0),
        export_service=SimpleNamespace(
            export_plan_week=lambda plan_id, week_number, start_date, force_overwrite=True, validation_decision=None: None
        ),
    )
    return Orchestrator(container=container)
    """Perform build orchestrator."""


def test_run_end_to_end_week_skips_rollover_when_not_due(monkeypatch):
    orch = build_orchestrator()
    monkeypatch.setattr(
        Orchestrator,
        "run_weekly_calibration",
        lambda self, reference_date: SimpleNamespace(message="ok", validation=None),
        raising=False,
    )

    result = orch.run_end_to_end_week(reference_date=date(2024, 1, 7))

    assert result.rollover_triggered is False
    assert result.rollover is None
    """Perform test run end to end week skips rollover when not due."""


def test_run_end_to_end_week_hands_normal_plan_owner_to_calibration(monkeypatch):
    orch = build_orchestrator()
    orch.dal._active_plan = {
        "id": 700,
        "profile_id": 41,
        "start_date": date(2024, 1, 1),
        "weeks": 8,
    }
    calls: list[tuple[date, int | None]] = []

    def calibrate(self, reference_date, *, profile_id=None):
        calls.append((reference_date, profile_id))
        return SimpleNamespace(message="ok", validation=None)

    monkeypatch.setattr(
        Orchestrator,
        "run_weekly_calibration",
        calibrate,
        raising=False,
    )

    orch.run_end_to_end_week(reference_date=date(2024, 1, 7))

    assert calls == [(date(2024, 1, 7), 41)]


def test_run_end_to_end_week_keeps_null_owned_plan_in_legacy_lane(monkeypatch):
    orch = build_orchestrator()
    orch.dal._active_plan = {
        "id": 701,
        "profile_id": None,
        "start_date": date(2024, 1, 1),
        "weeks": 8,
    }
    calls: list[tuple[date, int | None]] = []

    def calibrate(self, reference_date, *, profile_id=None):
        calls.append((reference_date, profile_id))
        return SimpleNamespace(message="ok", validation=None)

    monkeypatch.setattr(
        Orchestrator,
        "run_weekly_calibration",
        calibrate,
        raising=False,
    )

    orch.run_end_to_end_week(reference_date=date(2024, 1, 7))

    assert calls == [(date(2024, 1, 7), None)]
