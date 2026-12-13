from __future__ import annotations

from contextlib import contextmanager
from datetime import date
from types import SimpleNamespace

import pytest

from pete_e.application.exceptions import ServiceUnavailableError, ValidationError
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
        wger_client=SimpleNamespace(),
        plan_service=SimpleNamespace(create_next_plan_for_cycle=lambda start_date: 5),
        export_service=SimpleNamespace(
            export_plan_week=lambda plan_id, week_number, start_date, force_overwrite=True, validation_decision=None: {"status": "exported"}
        ),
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


def test_run_end_to_end_week_triggers_rollover(monkeypatch: pytest.MonkeyPatch):
    plan_service_calls = []
    export_calls = []

    plan_service = SimpleNamespace(
        create_next_plan_for_cycle=lambda start_date: plan_service_calls.append(start_date) or 11
    )
    export_service = SimpleNamespace(
        export_plan_week=lambda plan_id, week_number, start_date, force_overwrite=True, validation_decision=None: export_calls.append(
            (plan_id, week_number, start_date, validation_decision)
        )
    )
    dal = StubDal(active_plan={"start_date": date(2024, 4, 1), "weeks": 4})
    container = build_stub_container(
        dal=dal,
        wger_client=SimpleNamespace(),
        plan_service=plan_service,
        export_service=export_service,
    )
    orch = Orchestrator(container=container)

    monkeypatch.setattr(
        Orchestrator,
        "run_weekly_calibration",
        lambda self, reference_date: SimpleNamespace(message="ok", validation=None),
        raising=False,
    )

    result = orch.run_end_to_end_week(reference_date=date(2024, 4, 28))

    assert result.rollover_triggered is True
    assert plan_service_calls == [date(2024, 4, 29)]
    assert export_calls == [(11, 1, date(2024, 4, 29), None)]
    """Perform test run end to end week triggers rollover."""


def test_run_end_to_end_week_syncs_completed_week_before_calibration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[tuple[str, object]] = []

    class SyncService:
        def run_wger_only(self, *, start_date: date, end_date: date) -> DailySyncResult:
            events.append(("sync", (start_date, end_date)))
            return DailySyncResult(True, (), {"Wger": "ok"}, ())

    container = build_stub_container(
        dal=StubDal(active_plan={"id": 13, "start_date": date(2024, 4, 22), "weeks": 4}),
        wger_client=SimpleNamespace(),
        plan_service=SimpleNamespace(create_next_plan_for_cycle=lambda start_date: 99),
        export_service=SimpleNamespace(
            export_plan_week=lambda **kwargs: events.append(("export", kwargs))
        ),
        daily_sync_service=SyncService(),
    )
    orch = Orchestrator(container=container)
    monkeypatch.setattr(
        Orchestrator,
        "run_weekly_calibration",
        lambda self, reference_date: events.append(("calibrate", reference_date))
        or SimpleNamespace(message="ok", validation=None),
    )

    orch.run_end_to_end_week(reference_date=date(2024, 4, 28))

    assert events[0] == (
        "sync",
        (date(2024, 4, 22), date(2024, 4, 28)),
    )
    assert events[1] == ("calibrate", date(2024, 4, 28))
    assert events[2][0] == "export"


def test_run_end_to_end_week_aborts_before_calibration_when_wger_sync_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []

    class FailingSyncService:
        def run_wger_only(self, *, start_date: date, end_date: date) -> DailySyncResult:
            events.append(f"sync:{start_date}:{end_date}")
            return DailySyncResult(False, ("Wger",), {"Wger": "failed"}, ())

    container = build_stub_container(
        dal=StubDal(),
        wger_client=SimpleNamespace(),
        plan_service=SimpleNamespace(
            create_next_plan_for_cycle=lambda start_date: events.append("plan")
        ),
        export_service=SimpleNamespace(
            export_plan_week=lambda **kwargs: events.append("export")
        ),
        daily_sync_service=FailingSyncService(),
    )
    orch = Orchestrator(container=container)
    monkeypatch.setattr(
        Orchestrator,
        "run_weekly_calibration",
        lambda self, reference_date: events.append("calibrate"),
    )

    with pytest.raises(ServiceUnavailableError) as exc_info:
        orch.run_end_to_end_week(reference_date=date(2024, 4, 28))

    assert exc_info.value.code == "weekly_wger_sync_failed"
    assert events == ["sync:2024-04-22:2024-04-28"]


def test_repair_active_plan_syncs_recalculates_repairs_and_republishes() -> None:
    events: list[tuple[str, object]] = []

    class SyncService:
        def run_wger_only(self, *, start_date: date, end_date: date) -> DailySyncResult:
            events.append(("sync", (start_date, end_date)))
            return DailySyncResult(True, (), {"Wger": "ok"}, ())

    plan_service = SimpleNamespace(
        check_target_repair_available=lambda **kwargs: events.append(
            ("repair_preflight", kwargs)
        ),
        repair_missing_percentage_targets=lambda **kwargs: events.append(
            ("repair", kwargs)
        )
        or {
            "plan_id": 17,
            "weeks_checked": 4,
            "workouts_updated": 6,
            "lifts_repaired": ["bench"],
        }
    )
    export_service = SimpleNamespace(
        replace_stored_plan_week=lambda **kwargs: events.append(("replace", kwargs))
        or {"routine_id": 43, "status": "replaced"}
    )
    class DefaultPlanDal(StubDal):
        def get_effective_active_plan_for_default_profile(self):
            return self._active_plan

        def get_active_plan(self):
            raise AssertionError("target repair must prefer the default profile")

    container = build_stub_container(
        dal=DefaultPlanDal(
            active_plan={"id": 17, "start_date": date(2026, 8, 24), "weeks": 4}
        ),
        wger_client=SimpleNamespace(),
        plan_service=plan_service,
        export_service=export_service,
        daily_sync_service=SyncService(),
    )

    result = Orchestrator(container=container).repair_active_plan_targets(
        date(2026, 8, 25)
    )

    assert events == [
        ("repair_preflight", {"plan_id": 17}),
        ("sync", (date(2026, 8, 12), date(2026, 8, 25))),
        (
            "repair",
            {
                "plan_id": 17,
                "weeks": 4,
                "recalibrate_training_maxes": True,
            },
        ),
        (
            "replace",
            {
                "plan_id": 17,
                "week_number": 1,
                "start_date": date(2026, 8, 24),
            },
        ),
    ]
    assert result["workouts_updated"] == 6
    assert result["replacement"] == {"routine_id": 43, "status": "replaced"}


def test_default_profile_plan_drives_daily_export_and_day_context() -> None:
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

    export_context = orchestrator._resolve_daily_export_context(  # noqa: SLF001
        date(2026, 8, 25)
    )
    plan_rows = orchestrator._load_plan_for_day(date(2026, 8, 25))  # noqa: SLF001

    assert export_context["plan_id"] == 73
    assert plan_rows == [
        {
            "workout_date": date(2026, 8, 25),
            "exercise_name": "Profile session",
        }
    ]
    assert dal.day_reads == [(41, date(2026, 8, 25))]


def test_run_end_to_end_week_exports_when_rollover_skipped(monkeypatch: pytest.MonkeyPatch):
    export_calls: list[tuple[int, int, date, object]] = []
    export_service = SimpleNamespace(
        export_plan_week=lambda plan_id, week_number, start_date, force_overwrite=True, validation_decision=None: export_calls.append(
            (plan_id, week_number, start_date, validation_decision)
        )
    )
    dal = StubDal(active_plan={"id": 13, "start_date": date(2024, 4, 22), "weeks": 4})
    container = build_stub_container(
        dal=dal,
        wger_client=SimpleNamespace(),
        plan_service=SimpleNamespace(create_next_plan_for_cycle=lambda start_date: 99),
        export_service=export_service,
    )
    orch = Orchestrator(container=container)

    monkeypatch.setattr(
        Orchestrator,
        "run_weekly_calibration",
        lambda self, reference_date: SimpleNamespace(message="ok", validation=None),
        raising=False,
    )

    result = orch.run_end_to_end_week(reference_date=date(2024, 4, 28))

    assert result.rollover_triggered is False
    assert export_calls == [(13, 2, date(2024, 4, 29), None)]
    """Perform test run end to end week exports when rollover skipped."""


def test_run_end_to_end_week_repeats_prior_week_when_adherence_is_low(monkeypatch: pytest.MonkeyPatch):
    export_calls: list[tuple[int, int, date, object]] = []
    export_service = SimpleNamespace(
        export_plan_week=lambda plan_id, week_number, start_date, force_overwrite=True, validation_decision=None: export_calls.append(
            (plan_id, week_number, start_date, validation_decision)
        )
    )
    dal = StubDal(active_plan={"id": 13, "start_date": date(2024, 4, 22), "weeks": 4})
    container = build_stub_container(
        dal=dal,
        wger_client=SimpleNamespace(),
        plan_service=SimpleNamespace(create_next_plan_for_cycle=lambda start_date: 99),
        export_service=export_service,
    )
    orch = Orchestrator(container=container)

    low_adherence_validation = SimpleNamespace(
        recommendation=SimpleNamespace(
            metrics={
                "adherence": {
                    "available": True,
                    "ratio": 0.0,
                }
            }
        )
    )
    monkeypatch.setattr(
        Orchestrator,
        "run_weekly_calibration",
        lambda self, reference_date: SimpleNamespace(message="ok", validation=low_adherence_validation),
        raising=False,
    )

    result = orch.run_end_to_end_week(reference_date=date(2024, 4, 28))

    assert result.rollover_triggered is False
    assert export_calls == [(13, 1, date(2024, 4, 29), low_adherence_validation)]
    """Perform test run end to end week repeats prior week when adherence is low."""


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
        wger_client=SimpleNamespace(),
        plan_service=SimpleNamespace(),
        export_service=SimpleNamespace(),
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


def test_generate_strength_test_week_creates_and_exports():
    calls: list[tuple[str, object]] = []

    plan_service = SimpleNamespace(
        create_and_persist_strength_test_week=lambda start_date: calls.append(("create", start_date)) or 77
    )
    export_service = SimpleNamespace(
        export_plan_week=lambda plan_id, week_number, start_date, force_overwrite=True, validation_decision=None: calls.append(
            ("export", (plan_id, week_number, start_date))
        )
    )
    container = build_stub_container(
        dal=StubDal(),
        wger_client=SimpleNamespace(),
        plan_service=plan_service,
        export_service=export_service,
    )
    orch = Orchestrator(container=container)

    result = orch.generate_strength_test_week(start_date=date(2024, 5, 6))

    assert result is True
    assert calls == [
        ("create", date(2024, 5, 6)),
        ("export", (77, 1, date(2024, 5, 6))),
    ]
    """Perform test generate strength test week creates and exports."""


def test_generate_and_deploy_next_plan_uses_cycle_creation():
    calls: list[tuple[str, object]] = []

    plan_service = SimpleNamespace(
        create_next_plan_for_cycle=lambda start_date: calls.append(("cycle", start_date)) or 88,
        create_and_persist_531_block=lambda start_date: calls.append(("block", start_date)) or 99,
    )
    export_service = SimpleNamespace(
        export_plan_week=lambda plan_id, week_number, start_date, force_overwrite=True, validation_decision=None: calls.append(
            ("export", (plan_id, week_number, start_date))
        )
    )
    container = build_stub_container(
        dal=StubDal(),
        wger_client=SimpleNamespace(),
        plan_service=plan_service,
        export_service=export_service,
    )
    orch = Orchestrator(container=container)

    plan_id = orch.generate_and_deploy_next_plan(start_date=date(2024, 5, 6))

    assert plan_id == 88
    assert calls == [
        ("cycle", date(2024, 5, 6)),
        ("export", (88, 1, date(2024, 5, 6))),
    ]
    """Perform test generate and deploy next plan uses cycle creation."""


def test_generate_and_deploy_next_plan_rejects_unsupported_duration_before_generation():
    calls: list[tuple[str, object]] = []
    plan_service = SimpleNamespace(
        create_next_plan_for_cycle=lambda start_date: calls.append(("cycle", start_date)) or 88
    )
    container = build_stub_container(
        dal=StubDal(),
        wger_client=SimpleNamespace(),
        plan_service=plan_service,
        export_service=SimpleNamespace(
            export_plan_week=lambda **kwargs: calls.append(("export", kwargs))
        ),
    )
    orch = Orchestrator(container=container)

    with pytest.raises(ValidationError) as exc_info:
        orch.generate_and_deploy_next_plan(start_date=date(2024, 5, 6), weeks=1)

    assert exc_info.value.code == "unsupported_plan_duration"
    assert calls == []


def test_generate_strength_test_week_serializes_plan_generation():
    calls: list[tuple[str, object]] = []

    class LockingDal(StubDal):
        @contextmanager
        def hold_plan_generation_lock(self):
            calls.append(("lock_enter", None))
            try:
                yield
            finally:
                calls.append(("lock_exit", None))
            """Perform hold plan generation lock."""
        """Represent LockingDal."""

    plan_service = SimpleNamespace(
        create_and_persist_strength_test_week=lambda start_date: calls.append(("create", start_date)) or 77
    )
    export_service = SimpleNamespace(
        export_plan_week=lambda plan_id, week_number, start_date, force_overwrite=True, validation_decision=None: calls.append(
            ("export", (plan_id, week_number, start_date))
        )
    )
    container = build_stub_container(
        dal=LockingDal(),
        wger_client=SimpleNamespace(),
        plan_service=plan_service,
        export_service=export_service,
    )
    orch = Orchestrator(container=container)

    result = orch.generate_strength_test_week(start_date=date(2024, 5, 6))

    assert result is True
    assert calls == [
        ("lock_enter", None),
        ("create", date(2024, 5, 6)),
        ("export", (77, 1, date(2024, 5, 6))),
        ("lock_exit", None),
    ]
    """Perform test generate strength test week serializes plan generation."""
