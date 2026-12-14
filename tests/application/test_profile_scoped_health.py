from __future__ import annotations

from datetime import date, timedelta
from types import MethodType
from typing import Any

import pytest

from pete_e.application.exceptions import DataAccessError
from pete_e.application.orchestrator import Orchestrator
from pete_e.application.profile_health import ProfileHealthReader
from pete_e.domain.profile import UserProfile


TARGET = date(2026, 9, 4)


def _profile(profile_id: int | None = 7) -> UserProfile:
    return UserProfile(
        id=profile_id,
        slug="default",
        display_name="Default athlete",
        date_of_birth=date(1988, 1, 2),
        timezone="Europe/London",
        is_default=True,
        is_active=True,
    )


class _HealthDal:
    def __init__(self, *, error: Exception | None = None) -> None:
        self.error = error
        self.health_calls: list[tuple[int | None, date, date, str]] = []
        self.global_health_reads = 0

    def get_health_history_for_profile(
        self,
        profile_id: int | None,
        start_date: date,
        end_date: date,
        *,
        timezone_name: str,
    ) -> list[dict[str, Any]]:
        self.health_calls.append((profile_id, start_date, end_date, timezone_name))
        if self.error is not None:
            raise self.error
        return [
            {
                "date": TARGET - timedelta(days=offset),
                "weight_kg": 80.0 + offset / 10,
                "body_fat_pct": 20.0,
                "steps": 10_000,
                "sleep_asleep_minutes": 420,
                "hr_resting": 52,
                "hrv_sdnn_ms": 58,
            }
            for offset in range(35)
            if start_date <= TARGET - timedelta(days=offset) <= end_date
        ]

    def get_strength_history_for_profile(
        self, profile_id, start_date: date, end_date: date, *, timezone_name
    ):
        assert profile_id == 7
        assert timezone_name == "Europe/London"
        return [{
            "date": TARGET,
            "strength_volume_kg": 1_500,
            "profile_id": profile_id,
            "timezone": timezone_name,
            "connection_id": "scoped",
            "strength_status": "available",
        }]

    def get_global_strength_metrics_overview(self, target_date: date):
        columns = [
            "metric_name",
            "yesterday_value",
            "day_before_value",
            "avg_7d",
            "avg_14d",
            "avg_28d",
            "abs_change_d1",
            "pct_change_d1",
            "abs_change_7d",
            "pct_change_7d",
            "all_time_high",
            "all_time_low",
            "six_month_high",
            "six_month_low",
            "three_month_high",
            "three_month_low",
            "moving_avg_7d",
            "moving_avg_28d",
            "moving_avg_90d",
        ]
        return columns, []

    def get_historical_data(self, start_date: date, end_date: date):
        self.global_health_reads += 1
        raise AssertionError("global daily_summary history must not be queried")

    def get_metrics_overview(self, target_date: date):
        self.global_health_reads += 1
        raise AssertionError("global metrics overview must not be queried")


def test_reader_uses_exact_profile_health_and_scoped_strength() -> None:
    dal = _HealthDal()
    reader = ProfileHealthReader(dal, _profile(), target_date=TARGET)

    rows = reader.get_historical_data(TARGET - timedelta(days=6), TARGET)

    assert len(rows) == 7
    assert rows[-1]["weight_kg"] == 80.0
    assert rows[-1]["strength_volume_kg"] == 1_500
    assert rows[-1]["body_age_years"] is not None
    assert dal.health_calls == [
        (7, TARGET - timedelta(days=12), TARGET, "Europe/London")
    ]
    assert dal.global_health_reads == 0


def test_scoped_health_failure_never_falls_back_to_global_history() -> None:
    dal = _HealthDal(error=OSError("scoped health offline"))
    reader = ProfileHealthReader(dal, _profile(), target_date=TARGET)

    with pytest.raises(OSError, match="scoped health offline"):
        reader.get_historical_data(TARGET, TARGET)

    assert dal.global_health_reads == 0


class _ProfileService:
    def __init__(self, events: list[tuple[Any, ...]]) -> None:
        self.events = events
        self.calls = 0

    def resolve_profile(self, profile_slug=None, *, principal):
        self.calls += 1
        self.events.append(("profile", principal.machine_client_id))
        return _profile()


class _MessageDal(_HealthDal):
    def __init__(self, events: list[tuple[Any, ...]]) -> None:
        super().__init__()
        self.events = events

    def get_health_history_for_profile(
        self, profile_id, start_date, end_date, **kwargs
    ):
        self.events.append(("health", profile_id))
        return super().get_health_history_for_profile(
            profile_id,
            start_date,
            end_date,
            **kwargs,
        )

    def get_nutrition_daily_summary_for_profile(self, profile_id, target_date):
        self.events.append(("nutrition", profile_id))
        return {"meals_logged": 0}

    def get_nutrition_daily_summaries_for_profile(
        self, profile_id, start_date, end_date
    ):
        self.events.append(("nutrition_context", profile_id))
        return []

    def get_recent_running_workouts(self, *, days, end_date):
        return []

    def get_recent_strength_workouts(self, *, days, end_date):
        return []

    def get_effective_active_plan_for_profile(self, profile_id):
        return None

    def get_active_plan(self):
        return None


class _Narrative:
    def __init__(self) -> None:
        self.payload: dict[str, Any] | None = None

    def build_daily_narrative(self, payload):
        self.payload = payload
        return "Base health summary"


class _Voice:
    def __init__(self) -> None:
        self.request = None

    def compose(self, request, *, fallback_message):
        self.request = request
        return fallback_message


def test_message_reuses_one_resolved_profile_and_scoped_health_reader() -> None:
    events: list[tuple[Any, ...]] = []
    dal = _MessageDal(events)
    narrative = _Narrative()
    voice = _Voice()
    orchestrator = object.__new__(Orchestrator)
    orchestrator.dal = dal
    orchestrator.profile_service = _ProfileService(events)
    orchestrator.narrative_builder = narrative
    orchestrator.voice_service = voice
    orchestrator._build_morning_training_guidance = MethodType(
        lambda self, **kwargs: None,
        orchestrator,
    )

    message = orchestrator.build_daily_summary_message(TARGET)

    assert message.startswith("Base health summary")
    assert orchestrator.profile_service.calls == 1
    assert [event[:2] for event in events].count(("health", 7)) == 1
    assert events.index(("profile", "morning-orchestrator")) < events.index(
        ("health", 7)
    )
    assert events.index(("health", 7)) < events.index(("nutrition", 7))
    assert ("nutrition_context", 7) in events
    assert narrative.payload is not None
    assert narrative.payload["metrics"]["weight"]["yesterday_value"] == 80.0
    assert voice.request is not None
    assert voice.request.metrics_report["metrics"]["weight"]["yesterday_value"] == 80.0
    history = voice.request.recent_context["recent_workouts"]["completed_history"]
    assert history["status"] == "unavailable" and history["workout_count"] is None
    assert voice.request.coach_state["baselines"]["weight_avg_7d_kg"] is not None
    assert dal.global_health_reads == 0


def test_message_scoped_read_failure_keeps_required_failure_contract() -> None:
    events: list[tuple[Any, ...]] = []
    dal = _MessageDal(events)
    dal.error = OSError("profile health unavailable")
    orchestrator = object.__new__(Orchestrator)
    orchestrator.dal = dal
    orchestrator.profile_service = _ProfileService(events)
    orchestrator.narrative_builder = _Narrative()
    orchestrator.voice_service = _Voice()
    orchestrator._build_morning_training_guidance = MethodType(
        lambda self, **kwargs: None,
        orchestrator,
    )

    with pytest.raises(DataAccessError, match="profile health unavailable"):
        orchestrator.get_daily_summary(TARGET)

    assert dal.global_health_reads == 0


def test_absent_owned_birth_date_cannot_supply_a_body_age():
    profile = UserProfile(id=7, slug="athlete", display_name="Athlete")
    row = ProfileHealthReader(_HealthDal(), profile, target_date=TARGET).get_daily_summary(TARGET)
    assert row["weight_kg"] == 80
    assert row.get("body_age_years") is None


def test_daily_strength_wrong_owner_preserves_health_only():
    class OtherOwner(_HealthDal):
        def get_strength_history_for_profile(self, *args, **kwargs):
            rows = super().get_strength_history_for_profile(*args, **kwargs)
            return [*rows, dict(rows[0], profile_id=8)]

    reader = ProfileHealthReader(OtherOwner(), _profile(), target_date=TARGET)
    row = reader.get_daily_summary(TARGET)
    assert row["weight_kg"] == 80
    assert row["strength_status"] == "unavailable"
    assert row["strength_volume_kg"] is None


def test_missing_training_does_not_change_historical_body_age(monkeypatch):
    from pete_e.application.profile_workouts import ProfileWorkoutReader

    def history():
        return ProfileHealthReader(_HealthDal(), _profile(), target_date=TARGET).get_historical_data(
            TARGET - timedelta(days=6), TARGET
        )

    before = history()
    monkeypatch.setattr(ProfileWorkoutReader, "daily", lambda self: [])
    after = history()
    assert before[-1]["strength_volume_kg"] and not after[-1].get("strength_volume_kg")
    assert before[-1]["body_age_years"] is not None
    assert [r.get("body_age_years") for r in before] == [r.get("body_age_years") for r in after]
