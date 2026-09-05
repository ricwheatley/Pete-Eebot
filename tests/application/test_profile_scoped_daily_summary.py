from __future__ import annotations

from datetime import date, timedelta
from types import MethodType
from typing import Any

import pytest

from pete_e.application import orchestrator as orchestrator_module
from pete_e.application.orchestrator import Orchestrator
from pete_e.application.telegram_listener import TelegramCommandListener
from pete_e.cli import messenger
from pete_e.domain.profile import UserProfile


TARGET = date(2026, 8, 23)


class _ProfileService:
    def __init__(
        self,
        profile: UserProfile | None,
        events: list[tuple[Any, ...]],
        *,
        error: Exception | None = None,
    ) -> None:
        self.profile = profile
        self.events = events
        self.error = error
        self.calls = 0

    def resolve_profile(self, profile_slug=None, *, principal):
        self.calls += 1
        self.events.append(("profile", principal.machine_client_id, profile_slug))
        if self.error is not None:
            raise self.error
        assert self.profile is not None
        return self.profile


class _ScopedNutritionDal:
    def __init__(
        self,
        rows: list[dict[str, Any]],
        events: list[tuple[Any, ...]],
        *,
        profile_state: dict[int, tuple[bool, bool]] | None = None,
        scoped_error: Exception | None = None,
    ) -> None:
        self.rows = rows
        self.events = events
        self.profile_state = profile_state or {}
        self.scoped_error = scoped_error
        self.global_reads = 0
        self.daily_reads: list[tuple[int | None, date]] = []
        self.context_reads: list[tuple[int | None, date, date]] = []

    def get_metrics_overview(self, target_date: date):
        return ["metric_name", "yesterday_value"], [("weight", 82.0)]

    def get_health_history_for_profile(
        self,
        profile_id: int | None,
        start_date: date,
        end_date: date,
        *,
        timezone_name: str,
    ):
        self.events.append(("health", profile_id, start_date, end_date, timezone_name))
        return []

    def get_nutrition_daily_summary(self, target_date: date):
        self.global_reads += 1
        raise AssertionError("global nutrition must not be queried")

    def _allowed(self, row: dict[str, Any], profile_id: int | None) -> bool:
        if row["profile_id"] == profile_id and profile_id is not None:
            return True
        if row["profile_id"] is not None:
            return False
        if profile_id is None:
            return True
        is_default, is_active = self.profile_state.get(profile_id, (False, False))
        return is_default and is_active

    def _summary(self, profile_id: int | None, target_date: date) -> dict[str, Any]:
        rows = [
            row
            for row in self.rows
            if row["local_date"] == target_date and self._allowed(row, profile_id)
        ]
        return {
            "local_date": target_date,
            "protein_g": sum(row["protein_g"] for row in rows),
            "carbs_g": sum(row["carbs_g"] for row in rows),
            "fat_g": sum(row["fat_g"] for row in rows),
            "alcohol_g": 0,
            "fiber_g": 0,
            "calories_est": sum(row["calories_est"] for row in rows),
            "meals_logged": len(rows),
        }

    def get_nutrition_daily_summary_for_profile(
        self,
        profile_id: int | None,
        target_date: date,
    ) -> dict[str, Any]:
        self.events.append(("nutrition", profile_id, target_date))
        self.daily_reads.append((profile_id, target_date))
        if self.scoped_error is not None:
            raise self.scoped_error
        return self._summary(profile_id, target_date)

    def get_nutrition_daily_summaries_for_profile(
        self,
        profile_id: int | None,
        start_date: date,
        end_date: date,
    ) -> list[dict[str, Any]]:
        self.events.append(("nutrition_context", profile_id, start_date, end_date))
        self.context_reads.append((profile_id, start_date, end_date))
        if self.scoped_error is not None:
            raise self.scoped_error
        rows: list[dict[str, Any]] = []
        current = start_date
        while current <= end_date:
            rows.append({**self._summary(profile_id, current), "date": current})
            current += timedelta(days=1)
        return rows

    def get_historical_data(self, start_date: date, end_date: date):
        return []

    def get_recent_running_workouts(self, *, days: int, end_date: date):
        return []

    def get_recent_strength_workouts(self, *, days: int, end_date: date):
        return []

    def get_effective_active_plan_for_profile(self, profile_id: int):
        return None

    def get_active_plan(self):
        return None


class _LegacyOnlyDal:
    def __init__(self) -> None:
        self.global_reads = 0

    def get_metrics_overview(self, target_date: date):
        return [], []

    def get_health_history_for_profile(self, *args, **kwargs):
        return []

    def get_nutrition_daily_summary(self, target_date: date):
        self.global_reads += 1
        return {
            "meals_logged": 1,
            "calories_est": 9_999,
            "protein_g": 999,
            "carbs_g": 999,
            "fat_g": 999,
        }


class _Narrative:
    def build_daily_narrative(self, payload: dict[str, Any]) -> str:
        return "Base summary"


class _Voice:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, str]] = []

    def compose(self, request: Any, *, fallback_message: str) -> str:
        self.calls.append((request, fallback_message))
        return fallback_message


class _Telegram:
    def get_updates(self, *, offset=None, limit: int, timeout: int):
        return []

    def send_message(self, message: str) -> bool:
        return True


def _profile(profile_id: int | None) -> UserProfile:
    return UserProfile(
        id=profile_id,
        slug="default",
        display_name="Default athlete",
        timezone="Europe/London",
        is_default=True,
        is_active=True,
    )


def _rows() -> list[dict[str, Any]]:
    return [
        {
            "profile_id": None,
            "local_date": TARGET,
            "protein_g": 40,
            "carbs_g": 50,
            "fat_g": 10,
            "calories_est": 450,
        },
        {
            "profile_id": 10,
            "local_date": TARGET,
            "protein_g": 60,
            "carbs_g": 100,
            "fat_g": 30,
            "calories_est": 950,
        },
        {
            "profile_id": 20,
            "local_date": TARGET,
            "protein_g": 900,
            "carbs_g": 900,
            "fat_g": 900,
            "calories_est": 9_000,
        },
    ]


def _orchestrator(
    dal: object,
    profile_service: _ProfileService,
    *,
    voice: _Voice | None = None,
) -> Orchestrator:
    orchestrator = object.__new__(Orchestrator)
    orchestrator.dal = dal
    orchestrator.profile_service = profile_service
    orchestrator.narrative_builder = _Narrative()
    orchestrator.voice_service = voice or _Voice()
    orchestrator._build_morning_training_guidance = MethodType(
        lambda self, **kwargs: None,
        orchestrator,
    )
    orchestrator._build_daily_supplemental_lines = MethodType(
        lambda self, target, **_kwargs: [],
        orchestrator,
    )
    return orchestrator


def test_cli_daily_message_uses_default_owned_plus_legacy_once_and_reuses_profile() -> None:
    events: list[tuple[Any, ...]] = []
    profile = _profile(10)
    profile_service = _ProfileService(profile, events)
    dal = _ScopedNutritionDal(
        _rows(),
        events,
        profile_state={10: (True, True), 20: (False, True)},
    )
    voice = _Voice()
    orchestrator = _orchestrator(dal, profile_service, voice=voice)

    message = messenger.build_daily_summary(
        orchestrator=orchestrator,
        target_date=TARGET,
    )

    nutrition_line = (
        "Yesterday you logged 1400 kcal with macros at 100g protein, "
        "150g carbs, and 40g fat."
    )
    assert message == f"Base summary\n\n{nutrition_line}"
    assert profile_service.calls == 1
    assert dal.daily_reads == [(10, TARGET)]
    assert dal.context_reads == [(10, TARGET - timedelta(days=13), TARGET)]
    assert dal.global_reads == 0
    assert events.index(("profile", "morning-orchestrator", None)) < events.index(
        ("nutrition", 10, TARGET)
    )

    request, fallback = voice.calls[0]
    assert fallback == message
    assert request.audience == {
        "name": "Default athlete",
        "timezone": "Europe/London",
    }
    assert request.recent_context["nutrition"]["last_7d"] == {
        "logging_days": 1,
        "meals_logged": 2,
        "protein_g_avg": 100.0,
        "carbs_g_avg": 150.0,
        "fat_g_avg": 40.0,
        "avg_alcohol_g": 0.0,
        "avg_fiber_g": 0.0,
        "avg_estimated_calories": 1400.0,
    }
    assert [fact.text for fact in request.must_include_facts] == [nutrition_line]


def test_settings_only_daily_message_reads_only_null_owned_rows() -> None:
    events: list[tuple[Any, ...]] = []
    profile_service = _ProfileService(_profile(None), events)
    dal = _ScopedNutritionDal(_rows(), events)

    message = _orchestrator(dal, profile_service).get_daily_summary(TARGET)

    assert message == (
        "Base summary\n\nYesterday you logged 450 kcal with macros at "
        "40g protein, 50g carbs, and 10g fat."
    )
    assert dal.daily_reads == [(None, TARGET)]
    assert dal.global_reads == 0


@pytest.mark.parametrize("persisted_state", [(False, True), (True, False)])
def test_changed_or_deactivated_default_does_not_gain_legacy_rows(
    persisted_state: tuple[bool, bool],
) -> None:
    events: list[tuple[Any, ...]] = []
    profile_service = _ProfileService(_profile(10), events)
    dal = _ScopedNutritionDal(
        _rows(),
        events,
        profile_state={10: persisted_state},
    )

    message = _orchestrator(dal, profile_service).get_daily_summary(TARGET)

    assert message == (
        "Base summary\n\nYesterday you logged 950 kcal with macros at "
        "60g protein, 100g carbs, and 30g fat."
    )
    assert dal.global_reads == 0


@pytest.mark.parametrize("scoped_error", [None, OSError("scoped database offline")])
def test_unavailable_or_failing_scoped_loader_never_uses_global_aggregate(
    monkeypatch: pytest.MonkeyPatch,
    scoped_error: Exception | None,
) -> None:
    events: list[tuple[Any, ...]] = []
    profile_service = _ProfileService(_profile(10), events)
    warnings: list[str] = []
    monkeypatch.setattr(orchestrator_module.log_utils, "warn", warnings.append)
    if scoped_error is None:
        dal: object = _LegacyOnlyDal()
    else:
        dal = _ScopedNutritionDal(
            _rows(),
            events,
            profile_state={10: (True, True)},
            scoped_error=scoped_error,
        )

    message = _orchestrator(dal, profile_service).get_daily_summary(TARGET)

    assert message == "Base summary"
    assert dal.global_reads == 0
    assert warnings == [
        "Failed to load nutrition summary for 2026-08-23: "
        + (
            "Profile-aware nutrition persistence is unavailable."
            if scoped_error is None
            else "scoped database offline"
        )
    ]


def test_profile_resolution_failure_omits_nutrition_without_any_persistence_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[tuple[Any, ...]] = []
    profile_service = _ProfileService(
        None,
        events,
        error=OSError("profile database offline"),
    )
    dal = _ScopedNutritionDal(
        _rows(),
        events,
        profile_state={10: (True, True)},
    )
    warnings: list[str] = []
    monkeypatch.setattr(orchestrator_module.log_utils, "warn", warnings.append)

    message = _orchestrator(dal, profile_service).build_daily_summary_message(TARGET)

    assert message == "Base summary"
    assert dal.daily_reads == []
    assert dal.context_reads == []
    assert dal.global_reads == 0
    assert warnings == [
        "Failed to resolve the health and nutrition profile for 2026-08-23: "
        "profile database offline"
    ]


def test_telegram_summary_uses_the_authoritative_profile_scoped_builder(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    class _FixedDate(date):
        @classmethod
        def today(cls) -> date:
            return cls(2026, 8, 24)

    events: list[tuple[Any, ...]] = []
    profile_service = _ProfileService(_profile(10), events)
    dal = _ScopedNutritionDal(
        _rows(),
        events,
        profile_state={10: (True, True)},
    )
    orchestrator = _orchestrator(dal, profile_service)
    monkeypatch.setattr(orchestrator_module, "date", _FixedDate)
    listener = TelegramCommandListener(
        offset_path=tmp_path / "offset.json",
        telegram_client=_Telegram(),
        summary_builder=orchestrator,
    )

    assert listener._handle_summary() == (
        "Base summary\n\nYesterday you logged 1400 kcal with macros at "
        "100g protein, 150g carbs, and 40g fat."
    )
    assert dal.daily_reads == [(10, TARGET)]
    assert dal.global_reads == 0
