from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from pete_e.application.orchestrator import Orchestrator
from pete_e.domain.profile import UserProfile
from pete_e.infrastructure.telegram_client import TelegramClient
from tests.di_utils import build_stub_container


class _SummaryDal:
    def __init__(self, overview_rows: list[dict[str, object]]):
        self.overview_rows = overview_rows
        self.overview_requests: list[date] = []
        """Initialize this object."""

    def get_metrics_overview(self, target_date: date):
        self.overview_requests.append(target_date)
        if not self.overview_rows:
            return ["metric_name"], []

        columns = list(self.overview_rows[0].keys())
        rows = [tuple(row.get(col) for col in columns) for row in self.overview_rows]
        return columns, rows
        """Perform get metrics overview."""

    def close(self):  # pragma: no cover - compatibility
        pass
        """Perform close."""

    def get_nutrition_daily_summary(self, target_date: date):
        return {"meals_logged": 0}

    def get_nutrition_daily_summary_for_profile(
        self,
        profile_id: int | None,
        target_date: date,
    ):
        return self.get_nutrition_daily_summary(target_date)

    def get_historical_data(self, start_date: date, end_date: date):  # pragma: no cover - used in tests
        return []
        """Perform get historical data."""

    def get_health_history_for_profile(self, profile_id, start_date, end_date, **kwargs):
        self.overview_requests.append(end_date)
        historical = self.get_historical_data(start_date, end_date)
        if historical:
            return historical
        field_names = {
            "weight": "weight_kg",
            "resting_heart_rate": "hr_resting",
            "strength_volume": "strength_volume_kg",
        }
        current: dict[str, object] = {"date": end_date}
        previous: dict[str, object] = {"date": end_date - timedelta(days=1)}
        for overview in self.overview_rows:
            field = field_names.get(
                str(overview.get("metric_name")),
                str(overview.get("metric_name")),
            )
            current[field] = overview.get("yesterday_value")
            previous[field] = overview.get("day_before_value")
        return [previous, current]
    """Represent SummaryDal."""


class _TrainerDal(_SummaryDal):
    def __init__(self, overview_rows: list[dict[str, object]], *, plan_rows):
        super().__init__(overview_rows)
        self.plan_rows = plan_rows
        self.history_requests: list[tuple[date, date]] = []
        """Initialize this object."""

    def get_historical_data(self, start_date: date, end_date: date):
        self.history_requests.append((start_date, end_date))
        base = end_date - timedelta(days=1)
        return [
            {"date": base - timedelta(days=1), "weight_kg": 81.0, "steps": 9000},
            {"date": base, "weight_kg": 80.4, "steps": 12000},
        ]
        """Perform get historical data."""

    def get_plan_for_day(self, target_date: date):
        return ["workout_date", "exercise_name"], [
            (target_date, row) for row in self.plan_rows
        ]
        """Perform get plan for day."""
    """Represent TrainerDal."""


class _RunGuidanceDal(_SummaryDal):
    def __init__(self, overview_rows: list[dict[str, object]], *, action_date: date):
        super().__init__(overview_rows)
        self.action_date = action_date
        """Initialize this object."""

    def get_historical_data(self, start_date: date, end_date: date):
        rows = []
        for idx in range(60, 7, -1):
            rows.append(
                {
                    "date": self.action_date - timedelta(days=idx),
                    "hr_resting": 50.0,
                    "sleep_total_minutes": 420.0,
                    "hrv_sdnn_ms": 60.0,
                }
            )
        for idx in range(7, 0, -1):
            rows.append(
                {
                    "date": self.action_date - timedelta(days=idx),
                    "hr_resting": 54.0,
                    "sleep_total_minutes": 400.0,
                    "hrv_sdnn_ms": 56.0,
                }
            )
        return [row for row in rows if start_date <= row["date"] <= end_date]
        """Perform get historical data."""

    def get_recent_running_workouts(self, *, days: int, end_date: date):
        return [
            {"workout_date": end_date - timedelta(days=idx), "total_distance_km": distance}
            for idx, distance in enumerate([5.0, 4.0, 3.0])
        ]
        """Perform get recent running workouts."""

    def get_recent_running_workouts_for_profile(
        self,
        profile_id: int | None,
        *,
        days: int,
        end_date: date,
    ):
        return self.get_recent_running_workouts(days=days, end_date=end_date)

    def get_active_plan(self):
        return {
            "id": 7,
            "start_date": self.action_date,
            "weeks": 4,
            "is_active": True,
        }
        """Perform get active plan."""

    def get_plan_week_rows(self, plan_id: int, week_number: int):
        return [
            {
                "id": 21,
                "day_of_week": self.action_date.isoweekday(),
                "exercise_id": 530,
                "exercise_name": "Quality run",
                "sets": 1,
                "reps": 1,
                "is_cardio": True,
                "details": {"session_type": "tempo", "display_name": "Quality run"},
            }
        ]
        """Perform get plan week rows."""

    def get_plan_for_day(self, target_date: date):
        return ["workout_date", "exercise_name"], [(target_date, "Quality run")]
        """Perform get plan for day."""
    """Represent RunGuidanceDal."""


class _NarrativeBuilder:
    def __init__(self):
        self.calls: list[dict[str, object]] = []
        """Initialize this object."""

    def build_daily_narrative(self, metrics: dict[str, object]) -> str:
        self.calls.append(metrics)
        return "rendered-narrative"
        """Perform build daily narrative."""
    """Represent NarrativeBuilder."""


class _VoiceService:
    def __init__(self, response: str | None = None):
        self.response = response
        self.calls: list[object] = []

    def rewrite(self, draft_message: str) -> str:
        self.calls.append(draft_message)
        return self.response or draft_message

    def compose(self, request, *, fallback_message: str) -> str:
        self.calls.append(request)
        return self.response or fallback_message


class _StubTelegram(TelegramClient):
    def __init__(self):
        self.messages: list[str] = []
        """Initialize this object."""

    def send_message(self, message: str, *, chat_id: str | None = None) -> bool:  # type: ignore[override]
        self.messages.append(message)
        return True
        """Perform send message."""
    """Represent StubTelegram."""


def _orchestrator_for(
    dal,
    *,
    narrative_builder: _NarrativeBuilder | None = None,
    telegram_client: TelegramClient | None = None,
    export_service=None,
    voice_service=None,
):
    container = build_stub_container(
        dal=dal,
        wger_client=SimpleNamespace(),
        plan_service=SimpleNamespace(create_next_plan_for_cycle=lambda start_date: 1),
        export_service=export_service or SimpleNamespace(export_plan_week=lambda **_: {}),
        extra_overrides={TelegramClient: lambda _c: telegram_client or _StubTelegram()},
    )
    orchestrator = Orchestrator(
        container=container,
        narrative_builder=narrative_builder,
        voice_service=voice_service,
    )
    orchestrator._build_daily_supplemental_lines = lambda target, **kwargs: []
    return orchestrator
    """Perform orchestrator for."""


def test_get_daily_summary_uses_builder():
    overview_rows = [
        {
            "metric_name": "weight",
            "yesterday_value": 82.0,
            "day_before_value": 81.7,
        }
    ]
    dal = _SummaryDal(overview_rows)
    builder = _NarrativeBuilder()

    orch = _orchestrator_for(dal, narrative_builder=builder)

    result = orch.get_daily_summary(target_date=date(2024, 5, 2))

    assert result == "rendered-narrative"
    assert dal.overview_requests == [date(2024, 5, 2), date(2024, 5, 1)]
    assert builder.calls and "metrics" in builder.calls[0]
    """Perform test get daily summary uses builder."""


def test_build_daily_summary_message_uses_structured_voice_layer():
    dal = _SummaryDal([{"metric_name": "weight", "yesterday_value": 82.0}])
    builder = _NarrativeBuilder()
    voice_service = _VoiceService()

    orch = _orchestrator_for(dal, narrative_builder=builder, voice_service=voice_service)

    result = orch.build_daily_summary_message(target_date=date(2024, 5, 2))

    assert result == "rendered-narrative"
    assert voice_service.calls
    request = voice_service.calls[0]
    assert request.message_type == "daily_summary"
    assert request.metrics_report["metrics"]["weight"]["yesterday_value"] == 82.0
    """Perform test build daily summary message uses structured voice layer."""


class _StrengthOnlyRunGuidanceDal(_RunGuidanceDal):
    def get_plan_week_rows(self, plan_id: int, week_number: int):
        return [
            {
                "id": 11,
                "day_of_week": self.action_date.isoweekday(),
                "exercise_id": 184,
                "exercise_name": "Deadlifts",
                "sets": 1,
                "reps": 5,
                "rir": 1.0,
                "target_weight_kg": 120.0,
                "is_cardio": False,
                "details": {},
            },
            {
                "id": 12,
                "day_of_week": self.action_date.isoweekday(),
                "exercise_id": 507,
                "exercise_name": "Romanian Deadlift",
                "sets": 3,
                "reps": 10,
                "rir": 2.0,
                "target_weight_kg": 70.0,
                "is_cardio": False,
                "details": {},
            },
        ]
        """Perform get plan week rows."""

    def get_plan_for_day(self, target_date: date):
        return ["workout_date", "exercise_name"], [
            (target_date, "TRX Rows"),
            (target_date, "Deadlifts"),
        ]
        """Perform get plan for day."""
    """Represent StrengthOnlyRunGuidanceDal."""


class _RecordingExportService:
    def __init__(self):
        self.calls: list[dict[str, object]] = []
        """Initialize this object."""

    def export_plan_week(self, **kwargs):
        self.calls.append(kwargs)
        return {"status": "exported"}
        """Perform export plan week."""
    """Represent RecordingExportService."""


def test_get_daily_summary_appends_running_backoff_guidance():
    action_date = date(2024, 6, 10)
    overview_rows = [{"metric_name": "weight", "yesterday_value": 82.0}]
    dal = _RunGuidanceDal(overview_rows, action_date=action_date)
    builder = _NarrativeBuilder()
    export_service = _RecordingExportService()

    orch = _orchestrator_for(dal, narrative_builder=builder, export_service=export_service)

    result = orch.get_daily_summary(target_date=action_date)

    assert result.startswith("rendered-narrative")
    assert "Today's run adjustment for Quality run" in result
    assert "I've sent the updates to Wger for you." in result
    assert export_service.calls
    assert export_service.calls[0]["force_overwrite"] is True
    assert export_service.calls[0]["daily_adjustment"].adjust_runs is True
    """Perform test get daily summary appends running backoff guidance."""


def test_get_daily_summary_does_not_label_strength_plan_as_run_adjustment():
    action_date = date(2024, 6, 10)
    overview_rows = [{"metric_name": "weight", "yesterday_value": 82.0}]
    dal = _StrengthOnlyRunGuidanceDal(overview_rows, action_date=action_date)
    builder = _NarrativeBuilder()
    export_service = _RecordingExportService()

    orch = _orchestrator_for(dal, narrative_builder=builder, export_service=export_service)

    result = orch.get_daily_summary(target_date=action_date)

    assert result.startswith("rendered-narrative")
    assert "Run adjustment" not in result
    assert "adjust today's Deadlifts & Romanian Deadlift session" in result
    assert "I've sent the updates to Wger for you." in result
    assert export_service.calls[0]["daily_adjustment"].adjust_strength is True
    """Perform test get daily summary does not label strength plan as run adjustment."""


def test_morning_readiness_uses_selected_plan_owner_after_default_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    action_date = date(2026, 9, 7)

    class OwnedPlanDal(_RunGuidanceDal):
        def __init__(self) -> None:
            super().__init__([], action_date=action_date)
            self.health_profile_ids: list[int | None] = []
            self.running_profile_ids: list[int | None] = []

        def get_active_plan(self):
            return {
                "id": 700,
                "profile_id": 41,
                "start_date": action_date,
                "weeks": 4,
                "is_active": True,
            }

        def get_health_history_for_profile(
            self,
            profile_id,
            start_date,
            end_date,
            **kwargs,
        ):
            self.health_profile_ids.append(profile_id)
            return [
                {
                    "date": end_date,
                    "hr_resting": 50.0,
                    "health_owner": profile_id,
                }
            ]

        def get_historical_data(self, start_date, end_date):  # pragma: no cover
            raise AssertionError("morning readiness must not query global health")

        def get_recent_running_workouts_for_profile(
            self,
            profile_id: int | None,
            *,
            days: int,
            end_date: date,
        ):
            self.running_profile_ids.append(profile_id)
            return [
                {
                    "workout_date": end_date,
                    "total_distance_km": 8.0,
                    "running_owner": profile_id,
                }
            ]

        def get_recent_running_workouts(self, **_kwargs):  # pragma: no cover
            raise AssertionError("morning readiness must not query global running")

    class ProfileRepository:
        def get_profile_by_id(self, profile_id: int) -> UserProfile | None:
            if profile_id != 41:
                return None
            return UserProfile(
                id=41,
                slug="plan-owner",
                display_name="Plan owner",
                is_default=False,
            )

    captured: dict[str, object] = {}

    def capture_adjustment(**kwargs):
        captured.update(kwargs)
        return None

    monkeypatch.setattr(
        "pete_e.application.orchestrator.build_morning_training_adjustment",
        capture_adjustment,
    )
    dal = OwnedPlanDal()
    orchestrator = object.__new__(Orchestrator)
    orchestrator.dal = dal
    orchestrator.profile_service = SimpleNamespace(repository=ProfileRepository())

    result = orchestrator._build_morning_training_guidance(
        report_date=action_date,
        action_date=action_date,
        resolved_profile=UserProfile(
            id=99,
            slug="new-default",
            display_name="New default",
            is_default=True,
        ),
    )

    assert result is None
    assert dal.health_profile_ids == [41]
    assert dal.running_profile_ids == [41]
    assert captured["health_metrics"][0]["health_owner"] == 41  # type: ignore[index]
    assert captured["recent_runs"][0]["running_owner"] == 41  # type: ignore[index]


@pytest.mark.parametrize(
    "plan_rows, expected_fragment",
    [
        ([], "Aujourd'hui: Repos."),
        (["Bench Press", "Pull-Up"], "Bench Press & Pull-Up"),
    ],
)
def test_build_trainer_message_includes_session(plan_rows, expected_fragment):
    overview_rows = [{"metric_name": "weight", "yesterday_value": 82.0}]
    dal = _TrainerDal(overview_rows, plan_rows=plan_rows)
    telegram = _StubTelegram()

    orch = _orchestrator_for(dal, telegram_client=telegram)

    message = orch.build_trainer_message(message_date=date(2024, 5, 3))

    assert "Bonjour" in message
    assert expected_fragment in message
    """Perform test build trainer message includes session."""


def test_send_telegram_message_uses_client():
    overview_rows = [{"metric_name": "weight", "yesterday_value": 82.0}]
    dal = _SummaryDal(overview_rows)
    telegram = _StubTelegram()

    orch = _orchestrator_for(dal, telegram_client=telegram)

    assert orch.send_telegram_message("Salut") is True
    assert telegram.messages == ["Salut"]
    """Perform test send telegram message uses client."""



def test_get_daily_summary_includes_nutrition_macro_summary():
    target_date = date(2026, 5, 14)

    class _NutritionDal(_SummaryDal):
        def get_nutrition_daily_summary(self, target_date: date):
            return {
                "meals_logged": 3,
                "calories_est": 2450,
                "protein_g": 180,
                "carbs_g": 250,
                "fat_g": 70,
            }

    dal = _NutritionDal([{"metric_name": "weight", "yesterday_value": 82.0}])
    builder = _NarrativeBuilder()
    orch = _orchestrator_for(dal, narrative_builder=builder)

    result = orch.get_daily_summary(target_date=target_date)

    assert "Yesterday you logged 2450 kcal with macros at 180g protein, 250g carbs, and 70g fat." in result
