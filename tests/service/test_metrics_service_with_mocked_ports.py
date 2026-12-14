from __future__ import annotations

from datetime import date, timedelta

from pete_e.application.api_services import MetricsService
from pete_e.application.profile_service import ProfileService
from pete_e.application.running_goal import RunningGoalResolver
from pete_e.config import settings
from pete_e.domain.auth import trusted_profile_reader
from pete_e.domain.profile import UserProfile
from pete_e.domain.running_planner import RunningGoal


class CoachDal:
    def __init__(self):
        self.base = date(2024, 1, 1)
        self.running_profile_ids: list[int | None] = []
        """Initialize this object."""

    def get_metrics_overview(self, target_date):
        return ["metric_name"], []
        """Perform get metrics overview."""

    def get_daily_summary(self, target_date):
        return {
            "date": target_date,
            "weight_kg": 89.5,
            "sleep_asleep_minutes": 410,
            "hr_resting": 52,
            "hrv_sdnn_ms": 45,
            "strength_volume_kg": 12000,
            "body_fat_pct": 22.1,
        }
        """Perform get daily summary."""

    def get_historical_data(self, start_date, end_date):
        rows = []
        for offset in range((end_date - start_date).days + 1):
            day = start_date + timedelta(days=offset)
            recent = day >= end_date - timedelta(days=6)
            rows.append(
                {
                    "date": day,
                    "weight_kg": 90.0 if recent else 91.0,
                    "sleep_asleep_minutes": 390 if recent else 420,
                    "hr_resting": 53 if recent else 51,
                    "hrv_sdnn_ms": 44 if recent else 46,
                    "strength_volume_kg": 1000 if recent else 500,
                }
            )
        return rows
        """Perform get historical data."""

    def get_health_history_for_profile(
        self,
        profile_id,
        start_date,
        end_date,
        **kwargs,
    ):
        return self.get_historical_data(start_date, end_date)

    def get_recent_running_workouts(self, *, days, end_date):
        return [
            {
                "workout_date": end_date,
                "workout_type": "Outdoor Run",
                "duration_sec": 1800,
                "total_distance_km": 5.0,
                "pace_min_per_km": 6.0,
            }
        ]
        """Perform get recent running workouts."""

    def get_recent_running_workouts_for_profile(
        self,
        profile_id,
        *,
        days,
        end_date,
    ):
        self.running_profile_ids.append(profile_id)
        return self.get_recent_running_workouts(days=days, end_date=end_date)

    def get_recent_strength_workouts(self, *, days, end_date):
        return [
            {
                "workout_date": end_date,
                "exercise_name": "Squat",
                "sets": 3,
                "reps": 15,
                "volume_kg": 1500,
            }
        ]
        """Perform get recent strength workouts."""

    def get_nutrition_daily_summaries(self, start_date, end_date):
        return [
            {
                "date": end_date,
                "protein_g": 120,
                "carbs_g": 180,
                "fat_g": 70,
                "alcohol_g": 15,
                "fiber_g": 20,
                "calories_est": 1830,
                "meals_logged": 3,
            }
        ]

    def get_nutrition_daily_summaries_for_profile(
        self,
        profile_id,
        start_date,
        end_date,
    ):
        return self.get_nutrition_daily_summaries(start_date, end_date)
        """Perform get nutrition daily summaries."""

    def get_active_plan(self):
        return {"id": 10, "start_date": date(2024, 1, 1), "weeks": 4, "is_active": True}
        """Perform get active plan."""

    def get_latest_training_maxes(self):
        return {"squat": 120}
        """Perform get latest training maxes."""

    def get_latest_training_max_date(self):
        return date(2023, 12, 15)
        """Perform get latest training max date."""
    """Represent CoachDal."""


class ProfileRepo:
    def get_default_profile(self):
        return UserProfile(
            id=2,
            slug="athlete",
            display_name="Athlete",
            goal_weight_kg=82,
            height_cm=180,
            timezone="Europe/London",
            is_default=True,
        )

    def get_profile_by_slug(self, slug):
        if slug == "athlete":
            return self.get_default_profile()
        return None

    def get_default_profile_for_user(self, user_id):
        return self.get_default_profile()

    def get_profile_by_slug_for_user(self, user_id, slug):
        return self.get_profile_by_slug(slug)

    def list_profiles_for_user(self, user_id):
        return [self.get_default_profile()]

    def list_profiles(self):
        return [self.get_default_profile()]


def _principal():
    return trusted_profile_reader("metrics-service-test")


def test_daily_summary_adds_units_sources_and_quality():
    class HealthDal(CoachDal):
        def get_health_history_for_profile(self, profile_id, start_date, end_date, **kwargs):
            return [self.get_daily_summary(end_date)]

    payload = MetricsService(HealthDal()).daily_summary_for_profile("2024-01-08", principal=_principal())

    assert payload["metrics"]["weight_kg"]["unit"] == "kg"
    assert payload["metrics"]["weight_kg"]["source"] == "withings_or_body_age"
    assert payload["metrics"]["body_fat_pct"]["trust_level"] == "low"
    assert payload["data_quality"]["status"] == "complete"
    """Perform test daily summary adds units sources and quality."""


def test_profile_daily_summary_and_overview_use_scoped_health_boundary():
    class ScopedDal(CoachDal):
        def __init__(self):
            super().__init__()
            self.profile_reads: list[int | None] = []
            self.global_reads = 0

        def get_health_history_for_profile(
            self,
            profile_id,
            start_date,
            end_date,
            **kwargs,
        ):
            self.profile_reads.append(profile_id)
            return super().get_health_history_for_profile(
                profile_id,
                start_date,
                end_date,
                **kwargs,
            )

        def get_daily_summary(self, target_date):
            self.global_reads += 1
            raise AssertionError("global daily summary must not be read")

        def get_metrics_overview(self, target_date):
            self.global_reads += 1
            raise AssertionError("global overview must not be read")

    dal = ScopedDal()
    service = MetricsService(dal, profile_service=ProfileService(ProfileRepo()))

    daily = service.daily_summary_for_profile(
        "2024-01-08",
        principal=_principal(),
        profile_slug="athlete",
    )
    overview = service.overview_for_profile(
        "2024-01-08",
        principal=_principal(),
        profile_slug="athlete",
    )

    assert daily["metrics"]["weight_kg"]["value"] == 90.0
    assert overview["rows"]
    assert dal.profile_reads == [2, 2]
    assert dal.global_reads == 0


def test_coach_state_exposes_derived_flags_and_context():
    dal = CoachDal()
    payload = MetricsService(dal).coach_state("2024-01-08", principal=_principal())

    assert payload["derived"]["run_load_7d_km"] == 5.0
    # Unscoped summary strength must never leak into profile reporting.
    assert payload["derived"]["strength_load_7d_kg"] is None
    assert payload["summary"]["readiness_state"] in {"green", "amber", "red"}
    assert payload["plan_context"]["current_week_number"] == 2
    assert payload["nutrition"]["data_quality"]["nutrition_data_quality"] == "partial"
    assert payload["nutrition"]["last_7d"]["avg_alcohol_g"] == 15.0
    assert payload["nutrition"]["last_7d"]["avg_fiber_g"] == 20.0
    assert payload["goal_state"]["strength"]["training_maxes_kg"] == {"squat": 120}
    assert dal.running_profile_ids == [None]
    """Perform test coach state exposes derived flags and context."""


def test_coach_state_scoped_running_failure_uses_insufficient_history_only() -> None:
    class FailingScopedRunningDal(CoachDal):
        def get_recent_running_workouts_for_profile(self, *args, **kwargs):
            raise OSError("scoped running unavailable")

        def get_recent_running_workouts(self, **kwargs):  # pragma: no cover - guard
            raise AssertionError("coach state must not fall back to global running")

    payload = MetricsService(FailingScopedRunningDal()).coach_state(
        "2024-01-08",
        principal=_principal(),
    )

    assert payload["derived"]["run_load_7d_km"] is None
    assert payload["recent_workouts"]["running"] == []
    assert payload["recent_workouts"]["data_quality"]["running_available"] is False


def test_goal_state_keeps_settings_backed_default_without_profile_repository():
    payload = MetricsService(CoachDal()).goal_state(principal=_principal())

    assert payload["profile"]["slug"] == "default"
    assert payload["running_goal"] == {
        "target_race": settings.RUNNING_TARGET_RACE,
        "race_date": (
            settings.RUNNING_RACE_DATE.isoformat()
            if settings.RUNNING_RACE_DATE is not None
            else None
        ),
        "target_time": settings.RUNNING_TARGET_TIME,
        "weight_loss_target_kg": settings.RUNNING_WEIGHT_LOSS_TARGET_KG,
    }
    assert payload["body_composition_goal"]["goal_weight_kg"] == settings.USER_GOAL_WEIGHT_KG


def test_goal_state_can_use_database_backed_profile():
    service = MetricsService(CoachDal(), profile_service=ProfileService(ProfileRepo()))

    payload = service.goal_state(principal=_principal(), profile_slug="athlete")

    assert payload["profile"]["slug"] == "athlete"
    assert payload["body_composition_goal"]["goal_weight_kg"] == 82
    assert payload["body_composition_goal"]["height_cm"] == 180


def test_goal_state_uses_profile_aware_training_max_reader_without_shape_change():
    class ProfileTmDal(CoachDal):
        def __init__(self) -> None:
            self.profile_reads: list[int] = []

        def get_latest_training_maxes_for_profile(self, profile_id: int):
            self.profile_reads.append(profile_id)
            return {"squat": 155.0}

        def get_latest_training_max_date_for_profile(self, profile_id: int):
            self.profile_reads.append(profile_id)
            return date(2024, 1, 2)

    dal = ProfileTmDal()
    service = MetricsService(dal, profile_service=ProfileService(ProfileRepo()))

    payload = service.goal_state(principal=_principal(), profile_slug="athlete")

    assert payload["strength"] == {
        "training_maxes_kg": {"squat": 155.0},
        "training_max_last_measured_at": "2024-01-02",
    }
    assert dal.profile_reads == [2, 2]


def test_goal_state_and_coach_state_share_the_persisted_goal_resolution() -> None:
    class GoalRepository:
        def __init__(self) -> None:
            self.reads: list[int] = []

        def get_for_profile(self, profile_id: int) -> RunningGoal | None:
            self.reads.append(profile_id)
            return RunningGoal(
                target_race="10k",
                race_date=date(2026, 11, 1),
                target_time=None,
                weight_loss_target_kg=3.0,
            )

    repository = GoalRepository()
    service = MetricsService(
        CoachDal(),
        profile_service=ProfileService(ProfileRepo()),
        running_goal_resolver=RunningGoalResolver(
            settings_source=settings,
            repository=repository,
        ),
    )

    goal_state = service.goal_state(principal=_principal(), profile_slug="athlete")
    coach_state = service.coach_state(
        "2024-01-08", principal=_principal(), profile_slug="athlete"
    )

    expected = {
        "target_race": "10k",
        "race_date": "2026-11-01",
        "target_time": None,
        "weight_loss_target_kg": 3.0,
    }
    assert goal_state["running_goal"] == expected
    assert coach_state["goal_state"]["running_goal"] == expected
    assert repository.reads == [2, 2]
