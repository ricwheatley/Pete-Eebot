from __future__ import annotations

from contextlib import contextmanager
from datetime import date, timedelta
from datetime import datetime, timezone
from types import MethodType

import pytest

from pete_e.infrastructure.apple_parser import AppleHealthParser
from pete_e.infrastructure.apple_writer import AppleHealthWriter
from pete_e.infrastructure.apple_parser_types import WorkoutHeader, WorkoutHRPoint
from pete_e.application.plan_generation_context import (
    LegacyPlanGenerationContextAssembler,
)
from pete_e.application.orchestrator import Orchestrator
from pete_e.application.validation_service import ValidationService
from pete_e.application.profile_service import ProfileService
from pete_e.application.profile_health import ProfileHealthReader
from pete_e.domain.profile import UserProfile
from pete_e.infrastructure.postgres_dal import PostgresDal
from pete_e.infrastructure.profile_repository import PostgresProfileRepository
from pete_e.infrastructure.running_goal_repository import (
    PostgresRunningGoalRepository,
)
from pete_e.domain.running_planner import RunningGoal
from pete_e.config import settings


pytestmark = pytest.mark.integration


class _SingleConnectionPoolPort:
    """Expose one real psycopg connection through the DAL's pool port."""

    def __init__(self, connection) -> None:
        self._connection = connection
        self.closed = False

    @contextmanager
    def connection(self):
        yield self._connection


class _ScheduledSummaryDal:
    def __init__(self, dal: PostgresDal) -> None:
        self._dal = dal
        self.global_reads = 0

    def get_metrics_overview(self, target_date: date):
        return [], []

    def get_health_history_for_profile(self, profile_id, start_date, end_date, **kwargs):
        return []

    def get_recent_running_workouts_for_profile(
        self,
        profile_id,
        *,
        days,
        end_date,
    ):
        return self._dal.get_recent_running_workouts_for_profile(
            profile_id,
            days=days,
            end_date=end_date,
        )

    def get_nutrition_daily_summary(self, target_date: date):
        self.global_reads += 1
        raise AssertionError("scheduled summaries must not query the global aggregate")

    def get_nutrition_daily_summary_for_profile(
        self,
        profile_id: int | None,
        target_date: date,
    ):
        return self._dal.get_nutrition_daily_summary_for_profile(profile_id, target_date)


class _ScheduledNarrative:
    def build_daily_narrative(self, payload) -> str:
        return "Base summary"


class _FallbackVoice:
    def compose(self, request, *, fallback_message: str) -> str:
        return fallback_message


def test_nutrition_insert_uses_real_psycopg_and_rolls_back(postgres_connection) -> None:
    dal = PostgresDal(pool=_SingleConnectionPoolPort(postgres_connection))
    record = {
        "client_event_id": "integration-event-1",
        "dedupe_fingerprint": "integration-fingerprint-1",
        "eaten_at": "2026-08-20T12:30:00+00:00",
        "local_date": date(2026, 8, 20),
        "protein_g": 40,
        "carbs_g": 65,
        "fat_g": 18,
        "alcohol_g": 0,
        "fiber_g": 7,
        "estimated_total_calories": 582,
        "calories_est": 582,
        "source": "integration_test",
        "context": "post_run",
        "confidence": "high",
        "meal_label": "test meal",
        "notes": None,
        "raw_payload_json": {"lane": "postgres-integration"},
    }

    with postgres_connection.transaction(force_rollback=True):
        inserted, duplicate = dal.insert_nutrition_log(record)
        repeated, repeated_duplicate = dal.insert_nutrition_log(record)

        assert duplicate is False
        assert repeated_duplicate is True
        assert repeated["id"] == inserted["id"]
        with postgres_connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*) FROM nutrition_log WHERE client_event_id = %s",
                (record["client_event_id"],),
            )
            assert cursor.fetchone() == (1,)

    with postgres_connection.cursor() as cursor:
        cursor.execute(
            "SELECT count(*) FROM nutrition_log WHERE client_event_id = %s",
            (record["client_event_id"],),
        )
        assert cursor.fetchone() == (0,)


def test_profile_nutrition_ownership_summaries_updates_and_legacy_access_use_real_postgres(
    postgres_connection,
) -> None:
    dal = PostgresDal(pool=_SingleConnectionPoolPort(postgres_connection))
    target_date = date(2026, 8, 21)
    base_record = {
        "client_event_id": "profile-integration-event",
        "dedupe_fingerprint": "profile-integration-fingerprint",
        "eaten_at": "2026-08-21T12:30:00+00:00",
        "local_date": target_date,
        "protein_g": 40,
        "carbs_g": 65,
        "fat_g": 18,
        "alcohol_g": 0,
        "fiber_g": 7,
        "estimated_total_calories": 582,
        "calories_est": 582,
        "source": "profile-integration",
        "context": "post_run",
        "confidence": "high",
        "meal_label": "test meal",
        "notes": None,
        "raw_payload_json": {"claimed_profile_id": 999999},
        "profile_id": 999999,
    }

    with postgres_connection.transaction(force_rollback=True):
        default_profile_id = postgres_connection.execute(
            "SELECT id FROM user_profiles WHERE is_default = true"
        ).fetchone()[0]
        other_profile_id = postgres_connection.execute(
            """
            INSERT INTO user_profiles (slug, display_name, is_default)
            VALUES ('nutrition-other', 'Nutrition Other', false)
            RETURNING id
            """
        ).fetchone()[0]

        legacy, legacy_duplicate = dal.insert_nutrition_log_for_profile(
            None,
            base_record,
        )
        default_owned, default_duplicate = dal.insert_nutrition_log_for_profile(
            default_profile_id,
            base_record,
        )
        other_owned, other_duplicate = dal.insert_nutrition_log_for_profile(
            other_profile_id,
            base_record,
        )
        repeated_other, repeated_other_duplicate = dal.insert_nutrition_log_for_profile(
            other_profile_id,
            base_record,
        )

        assert legacy_duplicate is default_duplicate is other_duplicate is False
        assert repeated_other_duplicate is True
        assert repeated_other["id"] == other_owned["id"]
        assert legacy["profile_id"] is None
        assert default_owned["profile_id"] == default_profile_id
        assert other_owned["profile_id"] == other_profile_id
        assert len({legacy["id"], default_owned["id"], other_owned["id"]}) == 3

        default_summary = dal.get_nutrition_daily_summary_for_profile(
            default_profile_id,
            target_date,
        )
        other_summary = dal.get_nutrition_daily_summary_for_profile(
            other_profile_id,
            target_date,
        )
        settings_summary = dal.get_nutrition_daily_summary_for_profile(
            None,
            target_date,
        )
        assert default_summary["meals_logged"] == 1
        assert default_summary["protein_g"] == 40
        assert other_summary["meals_logged"] == 1
        assert settings_summary["meals_logged"] == 1
        assert [
            row["id"]
            for row in dal.get_nutrition_logs_for_profile(
                other_profile_id,
                target_date,
            )
        ] == [other_owned["id"]]

        with pytest.raises(KeyError):
            dal.update_nutrition_log_for_profile(default_profile_id, legacy["id"], {"protein_g": 41})
        with pytest.raises(KeyError):
            dal.update_nutrition_log(default_owned["id"], {})
        dal.update_nutrition_log_for_profile(
            default_profile_id,
            default_owned["id"],
            {"protein_g": 42},
        )
        with pytest.raises(KeyError):
            dal.update_nutrition_log_for_profile(
                other_profile_id,
                default_owned["id"],
                {"protein_g": 99},
            )
        with pytest.raises(KeyError):
            dal.update_nutrition_log_for_profile(
                other_profile_id,
                legacy["id"],
                {"protein_g": 99},
            )
        with pytest.raises(KeyError):
            dal.update_nutrition_log_for_profile(
                other_profile_id,
                9_999_999,
                {"protein_g": 99},
            )
        assert postgres_connection.execute(
            "SELECT protein_g FROM nutrition_log WHERE id = %s",
            (default_owned["id"],),
        ).fetchone() == (42,)

        postgres_connection.execute(
            "UPDATE user_profiles SET is_default = (id = %s)",
            (other_profile_id,),
        )
        with pytest.raises(KeyError):
            dal.update_nutrition_log_for_profile(
                default_profile_id,
                legacy["id"],
                {"protein_g": 50},
            )
        with pytest.raises(KeyError):
            dal.update_nutrition_log_for_profile(other_profile_id, legacy["id"], {"protein_g": 50})
        assert dal.update_nutrition_log(legacy["id"], {})["protein_g"] == 40
        assert dal.get_nutrition_daily_summaries_for_profile(
            other_profile_id, target_date, target_date
        )[0]["meals_logged"] == 1

        postgres_connection.execute(
            "UPDATE user_profiles SET is_active = false WHERE id = %s",
            (other_profile_id,),
        )
        with pytest.raises(KeyError):
            dal.update_nutrition_log_for_profile(
                other_profile_id,
                legacy["id"],
                {"protein_g": 55},
            )


def test_scheduled_summary_excludes_legacy_and_other_profile(
    postgres_connection,
) -> None:
    pool = _SingleConnectionPoolPort(postgres_connection)
    dal = PostgresDal(pool=pool)
    target_date = date(2026, 8, 24)
    record = {
        "client_event_id": "scheduled-summary-event",
        "dedupe_fingerprint": "scheduled-summary-fingerprint",
        "eaten_at": "2026-08-24T12:30:00+00:00",
        "local_date": target_date,
        "protein_g": 40,
        "carbs_g": 65,
        "fat_g": 18,
        "alcohol_g": 0,
        "fiber_g": 7,
        "estimated_total_calories": 582,
        "calories_est": 582,
        "source": "scheduled-summary-integration",
        "context": "post_run",
        "confidence": "high",
        "meal_label": "test meal",
        "notes": None,
        "raw_payload_json": {"lane": "scheduled-summary"},
    }

    with postgres_connection.transaction(force_rollback=True):
        default_profile_id = postgres_connection.execute(
            "SELECT id FROM user_profiles WHERE is_default = true AND is_active = true"
        ).fetchone()[0]
        other_profile_id = postgres_connection.execute(
            """
            INSERT INTO user_profiles (slug, display_name, is_default)
            VALUES ('scheduled-other', 'Scheduled Other', false)
            RETURNING id
            """
        ).fetchone()[0]
        dal.insert_nutrition_log_for_profile(None, record)
        dal.insert_nutrition_log_for_profile(default_profile_id, record)
        dal.insert_nutrition_log_for_profile(other_profile_id, record)

        message_dal = _ScheduledSummaryDal(dal)
        orchestrator = object.__new__(Orchestrator)
        orchestrator.dal = message_dal
        orchestrator.profile_service = ProfileService(
            PostgresProfileRepository(pool=pool)
        )
        orchestrator.narrative_builder = _ScheduledNarrative()
        orchestrator.voice_service = _FallbackVoice()
        orchestrator._build_morning_training_guidance = MethodType(
            lambda self, **kwargs: None,
            orchestrator,
        )
        orchestrator._build_daily_supplemental_lines = MethodType(
            lambda self, target, **_kwargs: [],
            orchestrator,
        )
        coach_profiles: list[int | None] = []
        orchestrator._load_coach_state_context = MethodType(
            lambda self, target, *, resolved_profile, health_reader=None: coach_profiles.append(
                resolved_profile.id
            )
            or {"profile": resolved_profile.as_public_dict()},
            orchestrator,
        )

        message = orchestrator.build_daily_summary_message(target_date)

        assert message == (
            "Base summary\n\nYesterday you logged 582 kcal with macros at "
            "40g protein, 65g carbs, and 18g fat."
        )
        assert coach_profiles == [default_profile_id]
        assert message_dal.global_reads == 0


def _parsed_apple_checkpoint_fixture() -> dict:
    return AppleHealthParser().parse(
        {
            "data": {
                "metrics": [
                    {
                        "name": "checkpoint_integration_metric",
                        "units": "count",
                        "data": [
                            {
                                "date": "2026-08-20 08:00:00 +0000",
                                "source": "Checkpoint Integration Watch",
                                "qty": 7,
                            }
                        ],
                    }
                ],
                "workouts": [],
            }
        }
    )


def test_apple_checkpoint_persistence_and_replay_use_real_postgres(
    postgres_connection,
) -> None:
    checkpoint = datetime(2026, 8, 20, 9, 0, tzinfo=timezone.utc)
    writer = AppleHealthWriter(postgres_connection)
    parsed = _parsed_apple_checkpoint_fixture()

    with postgres_connection.transaction(force_rollback=True):
        writer.upsert_all(parsed)
        writer.upsert_all(parsed)
        writer.save_last_import_timestamp(checkpoint)

        assert writer.get_last_import_timestamp() == checkpoint
        with postgres_connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT count(*)
                FROM "DailyMetric" AS daily_metric
                JOIN "MetricType" AS metric_type
                  ON metric_type.metric_id = daily_metric.metric_id
                JOIN "Device" AS device
                  ON device.device_id = daily_metric.device_id
                WHERE metric_type.name = %s AND device.name = %s
                """,
                ("checkpoint_integration_metric", "Checkpoint Integration Watch"),
            )
            assert cursor.fetchone() == (1,)


def _parsed_profile_health_fixture(
    *,
    steps_at_eight: float,
    steps_at_nine: float | None = None,
    resting_hr: int = 60,
    sleep_hours: float = 7.0,
    observation_date: date = date(2026, 9, 4),
) -> dict:
    day = observation_date.isoformat()
    previous_day = (observation_date - timedelta(days=1)).isoformat()
    step_rows = [
        {
            "date": f"{day} 08:00:00 +0100",
            "source": "Profile Health Watch",
            "qty": steps_at_eight,
        }
    ]
    if steps_at_nine is not None:
        step_rows.append(
            {
                "date": f"{day} 09:00:00 +0100",
                "source": "Profile Health Watch",
                "qty": steps_at_nine,
            }
        )
    return AppleHealthParser().parse(
        {
            "data": {
                "metrics": [
                    {"name": "step_count", "units": "count", "data": step_rows},
                    {
                        "name": "resting_heart_rate",
                        "units": "count/min",
                        "data": [
                            {
                                "date": f"{day} 08:00:00 +0100",
                                "source": "Profile Health Watch",
                                "qty": resting_hr,
                            }
                        ],
                    },
                    {
                        "name": "heart_rate",
                        "data": [
                            {
                                "date": f"{day} 08:00:00 +0100",
                                "source": "Profile Health Watch",
                                "Min": resting_hr - 10,
                                "Avg": resting_hr,
                                "Max": resting_hr + 10,
                            }
                        ],
                    },
                    {
                        "name": "sleep_analysis",
                        "data": [
                            {
                                "date": f"{day} 00:00:00 +0100",
                                "source": "Profile Health Watch",
                                "sleepStart": f"{previous_day} 22:00:00 +0100",
                                "sleepEnd": f"{day} 06:00:00 +0100",
                                "totalSleep": sleep_hours,
                            }
                        ],
                    },
                ],
                "workouts": [],
            }
        }
    )


def _parsed_running_workout(
    workout_id: str,
    *,
    start_time: datetime,
    distance_km: float,
    avg_hr: float = 140.0,
) -> dict:
    return {
        "daily_metric_points": [],
        "hr_summaries": [],
        "sleep_summaries": [],
        "workout_headers": [
            WorkoutHeader(
                workout_id=workout_id,
                type_name="Outdoor Run",
                device_name="Profile Running Watch",
                start_time=start_time,
                end_time=start_time + timedelta(minutes=30),
                duration_sec=1800.0,
                location="outdoor",
                total_distance_km=distance_km,
                total_active_energy_kj=1000.0,
                avg_intensity=None,
                elevation_gain_m=20.0,
                environment_temp_degc=None,
                environment_humidity_percent=None,
            )
        ],
        "workout_hr": [
            WorkoutHRPoint(
                workout_id=workout_id,
                offset_sec=0,
                hr_min=int(avg_hr - 10),
                hr_avg=avg_hr,
                hr_max=int(avg_hr + 10),
            )
        ],
        "workout_steps": [],
        "workout_energy": [],
        "workout_hr_recovery": [],
        "skipped_row_count": 0,
    }


def test_profile_running_ingestion_selection_and_authoritative_handoff_use_real_postgres(
    postgres_connection,
) -> None:
    pool = _SingleConnectionPoolPort(postgres_connection)
    dal = PostgresDal(pool=pool)
    target = date(2026, 9, 4)
    legacy_ids = (
        "20000000-0000-0000-0000-000000000001",
        "20000000-0000-0000-0000-000000000002",
        "20000000-0000-0000-0000-000000000003",
    )
    original_default_run = "20000000-0000-0000-0000-000000000004"
    other_run = "20000000-0000-0000-0000-000000000005"

    with postgres_connection.transaction(force_rollback=True):
        original_default_id = postgres_connection.execute(
            "SELECT id FROM user_profiles WHERE is_default = true AND is_active = true"
        ).fetchone()[0]
        other_profile_id = postgres_connection.execute(
            """
            INSERT INTO user_profiles (slug, display_name, is_default, is_active)
            VALUES ('running-other', 'Running Other', false, true)
            RETURNING id
            """
        ).fetchone()[0]

        for offset, workout_id in enumerate(legacy_ids):
            AppleHealthWriter(postgres_connection).upsert_all(
                _parsed_running_workout(
                    workout_id,
                    start_time=datetime(
                        2026,
                        9,
                        4,
                        7 + offset,
                        tzinfo=timezone.utc,
                    ),
                    distance_km=5.0 + offset,
                    avg_hr=130.0 + offset,
                )
            )
        AppleHealthWriter(
            postgres_connection,
            profile_id=original_default_id,
        ).upsert_all(
            _parsed_running_workout(
                original_default_run,
                start_time=datetime(2026, 9, 4, 18, tzinfo=timezone.utc),
                distance_km=10.0,
            )
        )
        AppleHealthWriter(
            postgres_connection,
            profile_id=other_profile_id,
        ).upsert_all(
            _parsed_running_workout(
                other_run,
                start_time=datetime(2026, 9, 4, 19, tzinfo=timezone.utc),
                distance_km=50.0,
            )
        )

        # Re-importing an existing legacy provider UUID under a persisted
        # profile must not guess/reassign ownership or mutate child samples.
        AppleHealthWriter(
            postgres_connection,
            profile_id=original_default_id,
        ).upsert_all(
            _parsed_running_workout(
                legacy_ids[0],
                start_time=datetime(2026, 9, 4, 7, tzinfo=timezone.utc),
                distance_km=99.0,
                avg_hr=199.0,
            )
        )

        default_rows = dal.get_recent_running_workouts_for_profile(
            original_default_id,
            days=1,
            end_date=target,
        )
        other_rows = dal.get_recent_running_workouts_for_profile(
            other_profile_id,
            days=1,
            end_date=target,
        )
        settings_rows = dal.get_recent_running_workouts_for_profile(
            None,
            days=1,
            end_date=target,
        )

        assert {str(row["workout_id"]) for row in default_rows} == {
            original_default_run,
        }
        assert [str(row["workout_id"]) for row in other_rows] == [other_run]
        assert {str(row["workout_id"]) for row in settings_rows} == set(legacy_ids)
        assert len(default_rows) == 1
        assert {row["workout_date"] for row in default_rows} == {target}

        preserved = postgres_connection.execute(
            """
            SELECT w.profile_id, w.total_distance_km, hr.hr_avg
            FROM "Workout" AS w
            JOIN "WorkoutHeartRate" AS hr ON hr.workout_id = w.workout_id
            WHERE w.workout_id = %s AND hr.offset_sec = 0
            """,
            (legacy_ids[0],),
        ).fetchone()
        assert preserved == (None, 5, 130.0)

        owners = dict(
            postgres_connection.execute(
                'SELECT workout_id::text, profile_id FROM "Workout" '
                "WHERE workout_id = ANY(%s::uuid[])",
                ([*legacy_ids, original_default_run, other_run],),
            ).fetchall()
        )
        assert owners == {
            legacy_ids[0]: None,
            legacy_ids[1]: None,
            legacy_ids[2]: None,
            original_default_run: original_default_id,
            other_run: other_profile_id,
        }

        postgres_connection.execute(
            """
            UPDATE user_profiles
            SET is_default = (id = %s)
            WHERE id IN (%s, %s)
            """,
            (other_profile_id, original_default_id, other_profile_id),
        )

        former_default = dal.get_recent_running_workouts_for_profile(
            original_default_id,
            days=1,
            end_date=target,
        )
        moved_default = dal.get_recent_running_workouts_for_profile(
            other_profile_id,
            days=1,
            end_date=target,
        )
        assert [str(row["workout_id"]) for row in former_default] == [
            original_default_run
        ]
        assert {str(row["workout_id"]) for row in moved_default} == {
            other_run,
        }

        assembler = LegacyPlanGenerationContextAssembler(
            data_source=dal,
            settings_source=settings,
            profile_source=PostgresProfileRepository(pool=pool),
        )
        context = assembler.assemble_for_profile(
            generation_date=target + timedelta(days=1),
            profile_id=original_default_id,
        )
        assert [
            str(row["workout_id"])
            for row in context.copy_running_observations()
        ] == [original_default_run]
        assert context.athlete_ref.profile_id == original_default_id
        assert context.provenance.recent_running_observations.source.value == (
            "profile_scoped_structured_running_observations"
        )

        postgres_connection.execute(
            "UPDATE user_profiles SET is_active = false WHERE id = %s",
            (other_profile_id,),
        )
        inactive_default = dal.get_recent_running_workouts_for_profile(
            other_profile_id,
            days=1,
            end_date=target,
        )
        assert [str(row["workout_id"]) for row in inactive_default] == [other_run]


def test_profile_health_sources_coexist_deduplicate_and_follow_default_authorization(
    postgres_connection,
) -> None:
    pool = _SingleConnectionPoolPort(postgres_connection)
    dal = PostgresDal(pool=pool)
    target = date(2026, 9, 4)

    with postgres_connection.transaction(force_rollback=True):
        default_profile_id = postgres_connection.execute(
            "SELECT id FROM user_profiles WHERE is_default = true AND is_active = true"
        ).fetchone()[0]
        other_profile_id = postgres_connection.execute(
            """
            INSERT INTO user_profiles (
                slug, display_name, date_of_birth, is_default, is_active
            ) VALUES ('health-other', 'Health Other', DATE '1988-01-02', false, true)
            RETURNING id
            """
        ).fetchone()[0]

        dal.save_withings_daily_for_profile(
            None,
            target,
            90.0,
            20.0,
            40.0,
            50.0,
        )
        dal.save_withings_daily_for_profile(
            default_profile_id,
            target,
            80.0,
            None,
            45.0,
            55.0,
        )
        raw_group = [{"grpid": 4242, "date": 1788480000, "comment": "owned-lane-test"}]
        for owner in (None, default_profile_id, other_profile_id, default_profile_id):
            dal.save_withings_measure_groups_for_profile(
                owner,
                day=target,
                measure_groups=raw_group,
            )
        dal.save_withings_daily_for_profile(
            other_profile_id,
            target,
            200.0,
            30.0,
            60.0,
            65.0,
        )
        dal.save_withings_daily_for_profile(
            default_profile_id,
            target,
            80.0,
            None,
            45.0,
            55.0,
        )

        legacy_apple = _parsed_profile_health_fixture(
            steps_at_eight=100,
            steps_at_nine=30,
            resting_hr=60,
            sleep_hours=7.0,
        )
        default_apple = _parsed_profile_health_fixture(
            steps_at_eight=120,
            resting_hr=50,
            sleep_hours=8.0,
        )
        other_apple = _parsed_profile_health_fixture(
            steps_at_eight=900,
            resting_hr=90,
            sleep_hours=9.0,
        )
        AppleHealthWriter(postgres_connection).upsert_all(legacy_apple)
        AppleHealthWriter(
            postgres_connection,
            profile_id=default_profile_id,
        ).upsert_all(default_apple)
        AppleHealthWriter(
            postgres_connection,
            profile_id=other_profile_id,
        ).upsert_all(other_apple)
        AppleHealthWriter(
            postgres_connection,
            profile_id=default_profile_id,
        ).upsert_all(default_apple)

        default_row = dal.get_health_history_for_profile(
            default_profile_id,
            target,
            target,
        )[0]
        other_row = dal.get_health_history_for_profile(
            other_profile_id,
            target,
            target,
        )[0]
        settings_row = dal.get_health_history_for_profile(None, target, target)[0]

        assert default_row["weight_kg"] == 80
        assert default_row["body_fat_pct"] is None
        assert default_row["steps"] == 120
        assert default_row["hr_resting"] == 50
        assert default_row["hr_avg"] == 50
        assert default_row["sleep_total_minutes"] == 480
        assert other_row["weight_kg"] == 200
        assert other_row["steps"] == 900
        assert other_row["hr_resting"] == 90
        assert other_row["hr_avg"] == 90
        assert other_row["sleep_total_minutes"] == 540
        assert settings_row["weight_kg"] == 90
        assert settings_row["steps"] == 130
        assert settings_row["hr_resting"] == 60
        assert settings_row["hr_avg"] == 60
        assert settings_row["sleep_total_minutes"] == 420

        assert postgres_connection.execute(
            "SELECT count(*) FROM withings_daily WHERE date = %s",
            (target,),
        ).fetchone() == (3,)
        assert postgres_connection.execute(
            "SELECT count(*) FROM withings_measure_groups WHERE grpid = 4242"
        ).fetchone() == (3,)
        assert postgres_connection.execute(
            'SELECT count(*) FROM "DailyHeartRateSummary" WHERE date = %s',
            (target,),
        ).fetchone() == (3,)
        assert postgres_connection.execute(
            'SELECT count(*) FROM "DailySleepSummary" WHERE date = %s',
            (target,),
        ).fetchone() == (3,)
        assert postgres_connection.execute(
            """
            SELECT count(*)
            FROM "DailyMetric" AS dm
            JOIN "MetricType" AS mt ON mt.metric_id = dm.metric_id
            WHERE mt.name = 'step_count'
              AND dm.date = TIMESTAMPTZ '2026-09-04 08:00:00 +0100'
            """
        ).fetchone() == (3,)

        postgres_connection.execute(
            """
            UPDATE user_profiles
            SET is_default = (id = %s)
            WHERE id IN (%s, %s)
            """,
            (other_profile_id, default_profile_id, other_profile_id),
        )
        former_default = dal.get_health_history_for_profile(
            default_profile_id,
            target,
            target,
        )[0]
        moved_default = dal.get_health_history_for_profile(
            other_profile_id,
            target,
            target,
        )[0]
        assert former_default["weight_kg"] == 80
        assert former_default["body_fat_pct"] is None
        assert former_default["steps"] == 120
        assert moved_default["weight_kg"] == 200
        assert moved_default["steps"] == 900

        postgres_connection.execute(
            "UPDATE user_profiles SET is_active = false WHERE id = %s",
            (other_profile_id,),
        )
        inactive_default = dal.get_health_history_for_profile(
            other_profile_id,
            target,
            target,
        )[0]
        assert inactive_default["steps"] == 900

        scoped_profile = UserProfile(
            id=default_profile_id,
            slug="default",
            display_name="Default",
            date_of_birth=date(1988, 1, 2),
            timezone="Europe/London",
            is_default=False,
        )
        derived = ProfileHealthReader(
            dal,
            scoped_profile,
            target_date=target,
        ).get_daily_summary(target)
        assert derived is not None
        assert derived["weight_kg"] == 80
        assert derived["body_age_years"] is not None


def test_explicit_plan_readiness_uses_its_owner_after_default_changes(
    postgres_connection,
) -> None:
    pool = _SingleConnectionPoolPort(postgres_connection)
    dal = PostgresDal(pool=pool)
    week_start = date(2026, 9, 7)

    with postgres_connection.transaction(force_rollback=True):
        original_default_id = postgres_connection.execute(
            "SELECT id FROM user_profiles WHERE is_default = true AND is_active = true"
        ).fetchone()[0]
        new_default_id = postgres_connection.execute(
            """
            INSERT INTO user_profiles (
                slug, display_name, date_of_birth, is_default, is_active
            ) VALUES ('readiness-new-default', 'New default', DATE '1990-01-02', false, true)
            RETURNING id
            """
        ).fetchone()[0]
        plan_id = postgres_connection.execute(
            """
            INSERT INTO training_plans (profile_id, start_date, weeks, is_active)
            VALUES (%s, %s, 1, true)
            RETURNING id
            """,
            (original_default_id, week_start),
        ).fetchone()[0]
        postgres_connection.execute(
            """
            INSERT INTO training_plan_weeks (plan_id, week_number, is_test)
            VALUES (%s, 1, false)
            """,
            (plan_id,),
        )

        for offset in range(4):
            observation_date = date(2026, 9, 4) - timedelta(days=offset)
            AppleHealthWriter(postgres_connection).upsert_all(
                _parsed_profile_health_fixture(
                    steps_at_eight=100,
                    resting_hr=60,
                    sleep_hours=7.0,
                    observation_date=observation_date,
                )
            )
            AppleHealthWriter(
                postgres_connection,
                profile_id=original_default_id,
            ).upsert_all(
                _parsed_profile_health_fixture(
                    steps_at_eight=200,
                    resting_hr=50,
                    sleep_hours=8.0,
                    observation_date=observation_date,
                )
            )
            AppleHealthWriter(
                postgres_connection,
                profile_id=new_default_id,
            ).upsert_all(
                _parsed_profile_health_fixture(
                    steps_at_eight=900,
                    resting_hr=90,
                    sleep_hours=4.0,
                    observation_date=observation_date,
                )
            )
        postgres_connection.execute(
            """
            UPDATE user_profiles
            SET is_default = (id = %s)
            WHERE id IN (%s, %s)
            """,
            (new_default_id, original_default_id, new_default_id),
        )

        service = ValidationService(
            dal,
            profile_source=PostgresProfileRepository(pool=pool),
        )
        decision = service.assess_plan_for_plan(int(plan_id), week_start)
        applied = service.apply_adjustment(decision)

        persisted = postgres_connection.execute(
            """
            SELECT tp.profile_id, pra.source_summary
            FROM plan_readiness_adjustments AS pra
            JOIN training_plans AS tp ON tp.id = pra.plan_id
            WHERE pra.id = %s
            """,
            (applied.adjustment_id,),
        ).fetchone()

        assert decision.recommendation.metrics["avg_rhr_7d"] == 50.0
        assert decision.recommendation.metrics["avg_sleep_7d"] == 480.0
        assert decision.source_summary["health_source"] == (
            "profile_scoped_health_sources"
        )
        assert applied.plan_id == plan_id
        assert persisted[0] == original_default_id
        assert persisted[1]["health_source"] == "profile_scoped_health_sources"


def test_apple_checkpoint_failure_rolls_back_health_write_in_real_postgres(
    postgres_connection,
) -> None:
    writer = AppleHealthWriter(postgres_connection)
    parsed = _parsed_apple_checkpoint_fixture()

    with postgres_connection.transaction(force_rollback=True):
        with pytest.raises(Exception):
            with postgres_connection.transaction():
                writer.upsert_all(parsed)
                writer.save_last_import_timestamp(None)  # type: ignore[arg-type]

        with postgres_connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT count(*)
                FROM "DailyMetric" AS daily_metric
                JOIN "MetricType" AS metric_type
                  ON metric_type.metric_id = daily_metric.metric_id
                JOIN "Device" AS device
                  ON device.device_id = daily_metric.device_id
                WHERE metric_type.name = %s AND device.name = %s
                """,
                ("checkpoint_integration_metric", "Checkpoint Integration Watch"),
            )
            assert cursor.fetchone() == (0,)


def test_profile_repository_scoped_queries_never_return_another_users_profile(
    postgres_connection,
) -> None:
    pool = _SingleConnectionPoolPort(postgres_connection)
    repository = PostgresProfileRepository(pool=pool)

    with postgres_connection.transaction(force_rollback=True):
        with postgres_connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO auth_users (username, username_normalized, password_hash)
                VALUES (%s, %s, %s)
                RETURNING id
                """,
                ("Profile Alice", "profile-alice", "integration-test-hash"),
            )
            alice_id = cursor.fetchone()[0]
            cursor.execute(
                """
                INSERT INTO auth_users (username, username_normalized, password_hash)
                VALUES (%s, %s, %s)
                RETURNING id
                """,
                ("Profile Bob", "profile-bob", "integration-test-hash"),
            )
            bob_id = cursor.fetchone()[0]
            cursor.execute(
                """
                INSERT INTO user_profiles (slug, display_name, is_default)
                VALUES (%s, %s, false)
                RETURNING id
                """,
                ("integration-alice", "Integration Alice"),
            )
            alice_profile_id = cursor.fetchone()[0]
            cursor.execute(
                """
                INSERT INTO user_profiles (slug, display_name, is_default)
                VALUES (%s, %s, false)
                RETURNING id
                """,
                ("integration-bob", "Integration Bob"),
            )
            bob_profile_id = cursor.fetchone()[0]
            cursor.executemany(
                """
                INSERT INTO auth_user_profiles (user_id, profile_id)
                VALUES (%s, %s)
                """,
                [(alice_id, alice_profile_id), (bob_id, bob_profile_id)],
            )

        assert (
            repository.get_profile_by_slug_for_user(alice_id, "integration-alice")
            is not None
        )
        assert (
            repository.get_profile_by_slug_for_user(alice_id, "integration-bob") is None
        )
        assert (
            repository.get_profile_by_slug_for_user(bob_id, "integration-alice") is None
        )
        assert (
            repository.get_default_profile_for_user(alice_id).slug
            == "integration-alice"
        )


def test_profile_running_goal_round_trip_nullability_isolation_and_foreign_key(
    postgres_connection,
) -> None:
    repository = PostgresRunningGoalRepository(
        pool=_SingleConnectionPoolPort(postgres_connection)
    )

    with postgres_connection.transaction(force_rollback=True):
        with postgres_connection.cursor() as cursor:
            cursor.executemany(
                """
                INSERT INTO user_profiles (slug, display_name, is_default)
                VALUES (%s, %s, false)
                """,
                [
                    ("goal-alice", "Goal Alice"),
                    ("goal-bob", "Goal Bob"),
                    ("goal-missing", "Goal Missing"),
                ],
            )
            profile_ids = dict(
                cursor.execute(
                    """
                    SELECT slug, id
                    FROM user_profiles
                    WHERE slug IN ('goal-alice', 'goal-bob', 'goal-missing')
                    """
                ).fetchall()
            )
            cursor.execute(
                """
                INSERT INTO profile_running_goals (
                    profile_id, target_race, race_date, target_time,
                    weight_loss_target_kg
                ) VALUES (%s, %s, %s, %s, %s)
                """,
                (
                    profile_ids["goal-alice"],
                    "half_marathon",
                    date(2027, 3, 14),
                    "01:38:00",
                    4.5,
                ),
            )
            cursor.execute(
                "INSERT INTO profile_running_goals (profile_id) VALUES (%s)",
                (profile_ids["goal-bob"],),
            )

        assert repository.get_for_profile(profile_ids["goal-alice"]) == RunningGoal(
            target_race="half_marathon",
            race_date=date(2027, 3, 14),
            target_time="01:38:00",
            weight_loss_target_kg=4.5,
        )
        assert repository.get_for_profile(profile_ids["goal-bob"]) == RunningGoal()
        assert repository.get_for_profile(profile_ids["goal-missing"]) is None

        with pytest.raises(Exception):
            with postgres_connection.transaction():
                postgres_connection.execute(
                    "INSERT INTO profile_running_goals (profile_id) VALUES (%s)",
                    (profile_ids["goal-alice"],),
                )

        with pytest.raises(Exception):
            with postgres_connection.transaction():
                postgres_connection.execute(
                    "INSERT INTO profile_running_goals (profile_id) VALUES (%s)",
                    (9_999_999_999,),
                )

        postgres_connection.execute(
            "DELETE FROM user_profiles WHERE id = %s",
            (profile_ids["goal-alice"],),
        )
        assert repository.get_for_profile(profile_ids["goal-alice"]) is None
