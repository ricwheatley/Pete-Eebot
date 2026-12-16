"""Stable, entirely synthetic examples of the production report projection."""

import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.encoders import jsonable_encoder

from pete_e.application.api_services import MetricsService
from pete_e.application.coach_reports import build_report
from pete_e.domain.profile import UserProfile
from pete_e.domain.running_planner import RunningGoal
from pete_e.domain.workout_evidence import CompletedWorkout, ObservedSet, SavedActivity
from pete_e.domain.workout_switch import WorkoutSwitch

pytestmark = pytest.mark.contract
NOW = datetime.fromisoformat("2026-06-15T06:30:00+00:00")
TODAY = date(2026, 6, 15)
DAY = timedelta(days=1)
PROFILE = UserProfile(20, "synthetic", "Private athlete", goal_weight_kg=76, timezone="Europe/London")
GOAL = RunningGoal("Autumn 10K", date(2026, 10, 11), "00:52:00")
EXAMPLES = Path(__file__).resolve().parents[1] / "integrations/chatgpt/examples"


class Source:
    empty = False
    lag = 0
    switched = True

    def get_workout_switch(self, profile_id):
        assert profile_id == 20
        if self.switched:
            return WorkoutSwitch(20, datetime(2025, 1, 1, tzinfo=timezone.utc), PROFILE.timezone)

    def get_health_history_for_profile(
        self, profile_id, start, end, *, timezone_name, include_sleep_times
    ):
        assert profile_id == 20 and timezone_name == PROFILE.timezone and include_sleep_times
        if self.empty:
            return []
        return [
            dict(
                date=TODAY - i * DAY,
                weight_kg=79.5 if i < 8 else 80,
                steps=8000 if i else None,
                hr_resting=56 if i < 7 else 50,
                hrv_sdnn_ms=49 if i < 7 else 57,
                sleep_start=NOW - i * DAY - timedelta(hours=8),
                sleep_end=NOW - i * DAY - timedelta(hours=1),
                sleep_total_minutes=420,
                sleep_asleep_minutes=390,
                sleep_awake_minutes=30,
                sleep_deep_minutes=60,
                sleep_core_minutes=245,
                sleep_rem_minutes=85,
            )
            for i in range(self.lag, 30)
            if start <= TODAY - i * DAY <= end
        ]

    def jefit_status(self, profile_id):
        assert profile_id == 20
        if self.empty:
            return dict(state="not configured")
        exercise = dict(name="Squat", exercise_id="squat", targets=["5 reps · 70 kg"] * 3)
        return dict(
            state="current",
            synced=NOW - timedelta(hours=1),
            routine_state="current",
            routine_synced=NOW - DAY,
            routine=dict(
                name="Base", days=[dict(name="Lower", week=1, rest=False, exercises=[exercise])]
            ),
        )

    def approved_jefit_history(self, window):
        assert window.profile_id == 20
        workouts = []
        for i, kg in [(3, 70), (10, 65)]:
            if self.empty or not window.start <= TODAY - i * DAY <= window.cutoff:
                continue
            sets = tuple(
                ObservedSet("squat", "weight_and_reps", 5, Decimal(kg), None, "log", str(n), "work")
                for n in range(3)
            )
            workouts.append(CompletedWorkout(20, UUID(int=1), UUID(int=2), str(i), NOW - i * DAY, sets))
        return SavedActivity(window, saved=tuple(workouts)) if workouts else None

    def get_recent_running_workouts_for_profile(self, profile_id, *, days, end_date):
        assert profile_id == 20
        if self.empty:
            return []
        # Two different UUIDs and one replay, near a Sunday/Monday boundary.
        first = dict(
            workout_id="one",
            start_time=datetime(2026, 6, 7, 23, 5),
            total_distance_km=5,
            duration_sec=1650,
            pace_min_per_km=5.5,
        )
        return [
            first,
            dict(first),
            dict(first, workout_id="two", start_time=datetime(2026, 6, 7, 22, 5)),
            dict(first, workout_id="three", start_time=datetime(2026, 6, 8, 16, 5)),
        ]

    def coach_other_workouts(self, profile_id, zone, start, end):
        assert profile_id == 20 and zone == PROFILE.timezone
        if not self.empty and start <= TODAY - 2 * DAY <= end:
            return [dict(date=TODAY - 2 * DAY, start=NOW - 2 * DAY, activity="HIIT", seconds=2700)]
        return []

    def coach_source_syncs(self, profile_id):
        assert profile_id == 20
        if self.empty:
            return {}
        return {
            "metrics": ("stale data" if self.lag else "current", NOW - timedelta(minutes=5)),
            "workouts": ("current", NOW - timedelta(minutes=20)),
        }

    def coach_nutrition_days(self, profile_id, start, end):
        assert profile_id == 20
        if self.empty:
            return []
        return [
            dict(
                date=TODAY - i * DAY,
                meals_logged=3,
                protein_g=120 + i,
                carbs_g=210,
                fat_g=70,
                alcohol_g=0,
                fiber_g=None,
                calories_est=1950 + 4 * i,
                last_meal=NOW - i * DAY + timedelta(hours=12),
                last_logged=NOW - i * DAY + timedelta(hours=13),
            )
            for i in range(14, 0, -1)
            if i != 2
        ]

    def get_plan_week_reference_for_profile(self, profile_id, start):
        assert profile_id == 20 and start.weekday() == 0
        return None if self.empty else {"week_number": 1}

    def get_plan_for_week_for_profile(self, profile_id, start):
        assert profile_id == 20
        return [], [
            dict(
                workout_date=start,
                day_of_week=1,
                exercise_name="Easy run",
                is_cardio=True,
                details={"session_type": "easy", "steps": [{"duration_minutes": 30, "speed_kph": 9}]},
            )
        ]

    def coach_reported_strength(self, profile_id, start, end):
        assert profile_id == 20
        return []


def example(kind, data=None, now=NOW):
    source = data or Source()
    return jsonable_encoder(
        build_report(source, PROFILE, GOAL, kind, MetricsService(source)._derive_coach_state, now=now)
    )


@pytest.fixture(autouse=True)
def local_clock(monkeypatch):
    monkeypatch.setattr("pete_e.application.profile_workouts.date_in_zone", lambda zone: TODAY)
    monkeypatch.setattr(
        "pete_e.application.api_services.alerts.emit_stale_ingest_if_needed",
        lambda **kwargs: pytest.fail("unexpected notification"),
    )


@pytest.mark.parametrize("kind", ["morning", "weekly"])
def test_examples(kind):
    assert example(kind) == json.loads((EXAMPLES / f"{kind}.json").read_text())


def test_morning_and_late_delivery():
    data = Source()
    data.lag = 4
    first = example("morning", data)
    assert first["morning"]["overnight"]["coverage"] == "stale"
    assert first["morning"]["pete"]["readiness_reasons"] == ["low_data_reliability"]
    assert first["sources"]["apple_health"]["last_success"][:10] == "2026-06-15"
    data.lag = 0
    result = example("morning", data)["morning"]
    assert result["overnight"]["start"] == "2026-06-14T23:30:00+01:00"
    assert result["overnight"]["classified_minutes"] == 420
    assert result["pete"]["summary"]["readiness_state"] == "red"
    assert result["pete"]["derived"]["sleep_debt_7d_minutes"] == 210
    assert result["fixed_plan"]["items"][0]["intent"] == "easy"
    assert result["adaptive_suggestion"] is None
    assert result["baseline"]["metrics"][0]["n"] == 28
    data.switched = False
    assert example("morning", data)["morning"]["adaptive_suggestion"]


def test_week_rollover_and_deduplication():
    before = example("weekly", now=datetime(2026, 6, 14, 22, 59, tzinfo=timezone.utc))["weekly"]
    after = example("weekly", now=datetime(2026, 6, 14, 23, 0, tzinfo=timezone.utc))["weekly"]
    assert before["completed"]["end"] == "2026-06-07"
    assert before["upcoming"]["start"] == "2026-06-15"
    assert after["completed"]["end"] == "2026-06-14"
    assert after["prior"]["recorded"]["run_km"] == 5
    assert after["completed"]["recorded"]["run_km"] == 10
    assert after["completed"]["recorded"]["run_seconds"] == 3300
    assert after["completed"]["recorded"]["volume_kg"] == 1050
    assert after["progression"][0]["prior_best_kg"] == 65
    assert after["progression"][0]["best_kg"] == 70
    nutrition = after["completed"]["nutrition"]
    assert nutrition["unlogged_days"] == 1 and nutrition["shortfall"] is None
    assert nutrition["logged_day_averages"]["avg_alcohol_g"] == 0
    assert nutrition["logged_day_averages"]["avg_fiber_g"] is None


def test_sparse_missing_and_rest_are_different():
    data = Source()
    data.empty = True
    result = example("morning", data)["morning"]
    assert result["fixed_plan"]["status"] == "missing"
    assert result["overnight"] is None
    assert result["recent"]["run_km"] is None
    assert all(m["n"] == 0 and m["mean"] is None for m in result["rolling"]["metrics"])
    assert example("weekly", data)["weekly"]["completed"]["recorded"]["strength_sets"] is None
    data.empty = False
    data.switched = False
    data.get_plan_for_week_for_profile = lambda *_: ([], [])
    assert example("morning", data)["morning"]["fixed_plan"]["status"] == "rest"


def test_rescheduled_and_substituted_work_is_not_an_inferred_match():
    data = Source()
    data.coach_reported_strength = lambda *_: [
        dict(
            scheduled=TODAY - 5 * DAY,
            performed_on=TODAY - 4 * DAY,
            status="completed",
            name="Row",
            sets=3,
            reps=8,
            target_weight_kg=30,
        )
    ]
    completed = example("weekly", data)["weekly"]["completed"]
    assert completed["reported_outcomes"][0]["performed_on"] == "2026-06-11"
    assert completed["recorded"]["strength"][0]["exercises"][0]["name"] == "Squat"
    assert all(row["adherence"] == "unknown" for row in completed["by_discipline"])


def test_old_observation_does_not_extend_coach_state_or_trigger_an_alert():
    source = Source()
    source.get_health_history_for_profile = lambda *args, **kwargs: [
        {"date": TODAY - 42 * DAY, "weight_kg": 81}
    ]
    morning = example("morning", source)["morning"]
    assert morning["pete"]["data_quality"]["last_sync_at"] is None
    assert morning["pete"]["summary"]["data_reliability_flag"] == "low"
