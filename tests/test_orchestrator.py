from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from pete_e.application.orchestrator import Orchestrator
from pete_e.domain.daily_sync import DailySyncResult
from tests.di_utils import build_stub_container


class StubDal:
    def __init__(self, active_plan: dict | None = None):
        self._active_plan = active_plan or {"start_date": date(2024, 1, 1), "weeks": 4}
        """Initialize this object."""

    def get_active_plan(self):
        return self._active_plan
        """Perform get active plan."""

    def close(self) -> None:  # pragma: no cover - unused
        pass
        """Perform close."""
    """Represent StubDal."""


class StubValidationService:
    def __init__(self, decision):
        self.decision = decision
        self.calls: list[date] = []
        """Initialize this object."""

    def validate_and_adjust_plan(self, week_start: date):
        self.calls.append(week_start)
        return self.decision
        """Perform validate and adjust plan."""
    """Represent StubValidationService."""


def _make_orchestrator(
    dal: StubDal | None = None,
    *,
    validation_service: StubValidationService | None = None,
):
    container = build_stub_container(
        dal=dal or StubDal(),
    )
    return Orchestrator(container=container, validation_service=validation_service)
    """Perform make orchestrator."""


def test_run_weekly_calibration_reports_message():
    result_obj = SimpleNamespace(explanation="All clear", needs_backoff=False)
    validation_service = StubValidationService(result_obj)

    orch = _make_orchestrator(validation_service=validation_service)
    result = orch.run_weekly_calibration(reference_date=date(2024, 5, 3))

    assert result.message == "All clear"
    assert result.validation is result_obj
    assert validation_service.calls == [date(2024, 5, 6)]
    """Perform test run weekly calibration reports message."""


def test_default_profile_plan_drives_daily_plan_and_day_context() -> None:
    class ProfileDal(StubDal):
        def __init__(self) -> None:
            super().__init__()
            self.day_reads: list[tuple[int, date]] = []

        def get_active_plan(self):
            raise AssertionError("default-profile consumers must not select legacy")

        def get_effective_active_plan_for_default_profile(self):
            return {
                "id": 73,
                "profile_id": 41,
                "start_date": date(2026, 8, 24),
                "weeks": 4,
            }

        def get_default_profile_id(self):
            return 41

        def get_plan_for_day_for_profile(self, profile_id: int, target: date):
            self.day_reads.append((profile_id, target))
            return ["workout_date", "exercise_name"], [
                (target, "Profile session")
            ]

    dal = ProfileDal()
    orchestrator = _make_orchestrator(dal)

    plan_context = orchestrator._resolve_daily_plan_context(  # noqa: SLF001
        date(2026, 8, 25)
    )
    plan_rows = orchestrator._load_plan_for_day(date(2026, 8, 25))  # noqa: SLF001

    assert plan_context["plan_id"] == 73
    assert plan_rows == [
        {
            "workout_date": date(2026, 8, 25),
            "exercise_name": "Profile session",
        }
    ]
    assert dal.day_reads == [(41, date(2026, 8, 25))]


def test_run_end_to_end_day_sends_summary(monkeypatch: pytest.MonkeyPatch):
    sent_messages: list[str] = []

    class StubDailySyncService:
        def run_full(self, *, days: int) -> DailySyncResult:
            assert days == 1
            return DailySyncResult(
                success=True,
                failures=(),
                statuses={"Withings": "ok"},
                alerts=("Alert A",),
            )
            """Perform run full."""
        """Represent StubDailySyncService."""

    container = build_stub_container(
        dal=StubDal(),
        daily_sync_service=StubDailySyncService(),
    )
    orch = Orchestrator(
        container=container,
        telegram_client=SimpleNamespace(
            send_message=lambda message: sent_messages.append(message) or True
        ),
    )

    monkeypatch.setattr(
        orch,
        "build_daily_summary_message",
        lambda target_date=None: "Daily summary ready",
    )

    result = orch.run_end_to_end_day(days=1, summary_date=date(2024, 5, 2))

    assert result.ingest_success is True
    assert result.summary_attempted is True
    assert result.summary_sent is True
    assert result.summary_target == date(2024, 5, 2)
    assert result.source_statuses == {"Withings": "ok"}
    assert result.undelivered_alerts == ["Alert A"]
    assert sent_messages == ["Daily summary ready"]
    """Perform test run end to end day sends summary."""
