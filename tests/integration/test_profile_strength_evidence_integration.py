from __future__ import annotations

from contextlib import contextmanager
from datetime import date
from uuid import uuid4

import psycopg
import pytest

from pete_e.application.exceptions import ConflictError
from pete_e.application.strength_test import (
    ManagedStrengthTestContext,
    StrengthTestService,
)
from pete_e.domain import schedule_rules
from pete_e.infrastructure.postgres_dal import PostgresDal


pytestmark = pytest.mark.integration


class _SingleConnectionPoolPort:
    def __init__(self, connection) -> None:
        self._connection = connection

    @contextmanager
    def connection(self):
        yield self._connection


def _create_profile(connection, slug: str) -> int:
    return int(
        connection.execute(
            """
            INSERT INTO user_profiles (slug, display_name, is_default)
            VALUES (%s, %s, false)
            RETURNING id
            """,
            (slug, slug.title()),
        ).fetchone()[0]
    )


def _result_values(plan_id: int) -> dict[str, object]:
    return {
        "plan_id": plan_id,
        "week_number": 1,
        "lift_code": "bench",
        "test_date": date(2026, 8, 24),
        "test_reps": 5,
        "test_weight_kg": 100.0,
        "e1rm_kg": 116.7,
        "tm_kg": 105.0,
    }


def test_profile_training_max_resolution_uniqueness_and_fk_cascades(
    postgres_connection,
) -> None:
    dal = PostgresDal(pool=_SingleConnectionPoolPort(postgres_connection))

    with postgres_connection.transaction(force_rollback=True):
        profile_a = _create_profile(postgres_connection, "strength-a")
        profile_b = _create_profile(postgres_connection, "strength-b")
        plan_a = int(
            postgres_connection.execute(
                """
                INSERT INTO training_plans (start_date, weeks, is_active)
                VALUES (%s, 1, false)
                RETURNING id
                """,
                (date(2026, 8, 24),),
            ).fetchone()[0]
        )
        plan_b = int(
            postgres_connection.execute(
                """
                INSERT INTO training_plans (start_date, weeks, is_active)
                VALUES (%s, 1, false)
                RETURNING id
                """,
                (date(2026, 8, 31),),
            ).fetchone()[0]
        )

        legacy_values = {
            "bench": 80.0,
            "squat": 140.0,
            "ohp": 50.0,
            "deadlift": 170.0,
        }
        for lift_code, tm_kg in legacy_values.items():
            dal.upsert_training_max(
                lift_code=lift_code,
                tm_kg=tm_kg,
                measured_at=date(2026, 8, 23),
                source="LEGACY",
            )
        dal.upsert_training_max(
            lift_code="bench",
            tm_kg=82.5,
            measured_at=date(2026, 8, 23),
            source="LEGACY_RETRY",
        )

        dal.upsert_profile_training_max(
            profile_id=profile_a,
            lift_code="bench",
            tm_kg=100.0,
            measured_at=date(2026, 8, 22),
            source="PROFILE_A",
        )
        dal.upsert_profile_training_max(
            profile_id=profile_b,
            lift_code="bench",
            tm_kg=70.0,
            measured_at=date(2026, 8, 22),
            source="PROFILE_B",
        )
        dal.upsert_profile_training_max(
            profile_id=profile_a,
            lift_code="bench",
            tm_kg=102.5,
            measured_at=date(2026, 8, 22),
            source="PROFILE_A_RETRY",
        )

        assert dal.get_latest_training_maxes() == {
            **legacy_values,
            "bench": 82.5,
        }
        assert dal.get_latest_training_maxes_for_profile(profile_a) == {
            "bench": 102.5,
            "deadlift": 170.0,
            "ohp": 50.0,
            "squat": 140.0,
        }
        assert dal.get_latest_training_maxes_for_profile(profile_b)["bench"] == 70.0
        assert dal.get_latest_training_max_sources_for_profile(profile_a) == {
            "bench": "profile",
            "deadlift": "legacy_fallback",
            "ohp": "legacy_fallback",
            "squat": "legacy_fallback",
        }
        assert postgres_connection.execute(
            """
            SELECT count(*)
            FROM training_max
            WHERE lift_code = 'bench' AND measured_at = %s
            """,
            (date(2026, 8, 22),),
        ).fetchone() == (2,)
        assert postgres_connection.execute(
            """
            SELECT count(*)
            FROM training_max
            WHERE profile_id IS NULL
              AND lift_code = 'bench'
              AND measured_at = %s
            """,
            (date(2026, 8, 23),),
        ).fetchone() == (1,)

        dal.insert_profile_strength_test_result(
            profile_id=profile_a,
            **_result_values(plan_a),
        )
        dal.insert_profile_strength_test_result(
            profile_id=profile_a,
            **_result_values(plan_a),
        )
        assert postgres_connection.execute(
            """
            SELECT count(*), min(profile_id)
            FROM strength_test_result
            WHERE plan_id = %s
            """,
            (plan_a,),
        ).fetchone() == (1, profile_a)
        with pytest.raises(ValueError, match="ownership conflicts"):
            dal.insert_strength_test_result(**_result_values(plan_a))

        dal.insert_profile_strength_test_result(
            profile_id=profile_b,
            **_result_values(plan_b),
        )
        postgres_connection.execute(
            "DELETE FROM training_plans WHERE id = %s",
            (plan_b,),
        )
        assert postgres_connection.execute(
            "SELECT count(*) FROM strength_test_result WHERE plan_id = %s",
            (plan_b,),
        ).fetchone() == (0,)

        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            with postgres_connection.transaction():
                dal.upsert_profile_training_max(
                    profile_id=9_999_999_999,
                    lift_code="bench",
                    tm_kg=100.0,
                    measured_at=date(2026, 8, 24),
                    source="INVALID",
                )

        postgres_connection.execute(
            "DELETE FROM user_profiles WHERE id = %s",
            (profile_a,),
        )
        assert postgres_connection.execute(
            "SELECT count(*) FROM training_max WHERE profile_id = %s",
            (profile_a,),
        ).fetchone() == (0,)
        assert postgres_connection.execute(
            "SELECT count(*) FROM strength_test_result WHERE profile_id = %s",
            (profile_a,),
        ).fetchone() == (0,)
        assert dal.get_latest_training_maxes()["bench"] == 82.5
        assert dal.get_latest_training_maxes_for_profile(profile_b)["bench"] == 70.0


def _create_managed_assessment(
    connection,
    *,
    profile_id: int,
    start_date: date,
) -> tuple[int, int, int]:
    episode_id = int(
        connection.execute(
            """
            INSERT INTO strength_programme_episodes (
                profile_id, template_key, template_version, start_date
            ) VALUES (%s, 'pete-531-strength', 1, %s)
            RETURNING id
            """,
            (profile_id, start_date),
        ).fetchone()[0]
    )
    plan_id = int(
        connection.execute(
            """
            INSERT INTO training_plans (
                start_date, weeks, is_active, metadata, profile_id
            ) VALUES (%s, 1, false, '{}'::jsonb, %s)
            RETURNING id
            """,
            (start_date, profile_id),
        ).fetchone()[0]
    )
    week_id = int(
        connection.execute(
            """
            INSERT INTO training_plan_weeks (plan_id, week_number, is_test)
            VALUES (%s, 1, true)
            RETURNING id
            """,
            (plan_id,),
        ).fetchone()[0]
    )
    stage_id = int(
        connection.execute(
            """
            INSERT INTO strength_episode_stages (
                episode_id, ordinal, stage_kind, block_number,
                planned_start_date, duration_weeks, status,
                generated_training_plan_id
            ) VALUES (%s, 0, 'assessment', NULL, %s, 1, 'active', %s)
            RETURNING id
            """,
            (episode_id, start_date, plan_id),
        ).fetchone()[0]
    )
    return episode_id, stage_id, week_id


def test_managed_evaluation_uses_authoritative_profile_plan_not_global_latest(
    postgres_connection,
) -> None:
    dal = PostgresDal(pool=_SingleConnectionPoolPort(postgres_connection))

    with postgres_connection.transaction(force_rollback=True):
        profile_a = _create_profile(postgres_connection, "assessment-a")
        profile_b = _create_profile(postgres_connection, "assessment-b")
        postgres_connection.execute(
            """
            INSERT INTO wger_exercise (id, uuid, name, is_main_lift)
            VALUES (%s, %s, 'Stage 4 Bench', true)
            ON CONFLICT (id) DO NOTHING
            """,
            (schedule_rules.BENCH_ID, uuid4()),
        )
        episode_a, stage_a, week_a = _create_managed_assessment(
            postgres_connection,
            profile_id=profile_a,
            start_date=date(2026, 8, 24),
        )
        episode_b, _stage_b, week_b = _create_managed_assessment(
            postgres_connection,
            profile_id=profile_b,
            start_date=date(2026, 8, 31),
        )
        plan_a = int(
            postgres_connection.execute(
                "SELECT plan_id FROM training_plan_weeks WHERE id = %s",
                (week_a,),
            ).fetchone()[0]
        )
        legacy_plan = int(
            postgres_connection.execute(
                """
                INSERT INTO training_plans (start_date, weeks, is_active, profile_id)
                VALUES (%s, 1, false, NULL)
                RETURNING id
                """,
                (date(2099, 1, 5),),
            ).fetchone()[0]
        )
        postgres_connection.execute(
            """
            INSERT INTO training_plan_weeks (plan_id, week_number, is_test)
            VALUES (%s, 1, true)
            """,
            (legacy_plan,),
        )
        for week_id in (week_a, week_b):
            postgres_connection.execute(
                """
                INSERT INTO training_plan_workouts (
                    week_id, day_of_week, exercise_id, sets, baseline_sets,
                    reps, is_cardio
                ) VALUES (%s, 1, %s, 1, 1, 1, false)
                """,
                (week_id, schedule_rules.BENCH_ID),
            )
        with postgres_connection.cursor() as cursor:
            cursor.executemany(
                """
                INSERT INTO wger_logs (
                    date, exercise_id, set_number, reps, weight_kg
                ) VALUES (%s, %s, 1, 5, %s)
                """,
                [
                    (date(2026, 8, 24), schedule_rules.BENCH_ID, 100.0),
                    (date(2026, 8, 31), schedule_rules.BENCH_ID, 200.0),
                ],
            )

        context = ManagedStrengthTestContext(
            profile_id=profile_a,
            episode_id=episode_a,
            assessment_stage_id=stage_a,
            assessment_plan_id=plan_a,
        )
        first = StrengthTestService(dal).evaluate_managed_test_week_and_update_tms(
            context
        )
        second = StrengthTestService(dal).evaluate_managed_test_week_and_update_tms(
            context
        )

        assert dal.get_latest_test_week()["plan_id"] == legacy_plan
        assert first.plan_id == second.plan_id == plan_a
        assert first.profile_id == second.profile_id == profile_a
        assert first.lifts_updated == second.lifts_updated == 1
        assert dal.get_latest_training_maxes_for_profile(profile_a) == {"bench": 105.0}
        assert dal.get_latest_training_maxes_for_profile(profile_b) == {}
        assert postgres_connection.execute(
            """
            SELECT count(*), min(profile_id)
            FROM strength_test_result
            WHERE plan_id = %s AND lift_code = 'bench'
            """,
            (plan_a,),
        ).fetchone() == (1, profile_a)

        wrong_profile = ManagedStrengthTestContext(
            profile_id=profile_b,
            episode_id=episode_a,
            assessment_stage_id=stage_a,
            assessment_plan_id=plan_a,
        )
        with pytest.raises(ConflictError) as wrong:
            StrengthTestService(dal).evaluate_managed_test_week_and_update_tms(
                wrong_profile
            )
        assert wrong.value.code == "strength_assessment_profile_conflict"

        unlinked_plan = int(
            postgres_connection.execute(
                """
                INSERT INTO training_plans (
                    start_date, weeks, is_active, profile_id
                ) VALUES (%s, 1, false, %s)
                RETURNING id
                """,
                (date(2026, 9, 7), profile_a),
            ).fetchone()[0]
        )
        postgres_connection.execute(
            """
            INSERT INTO training_plan_weeks (plan_id, week_number, is_test)
            VALUES (%s, 1, true)
            """,
            (unlinked_plan,),
        )
        with pytest.raises(ConflictError) as unlinked:
            StrengthTestService(dal).evaluate_managed_test_week_and_update_tms(
                ManagedStrengthTestContext(
                    profile_id=profile_a,
                    episode_id=episode_a,
                    assessment_stage_id=stage_a,
                    assessment_plan_id=unlinked_plan,
                )
            )
        assert unlinked.value.code == "strength_assessment_plan_unlinked"
        assert episode_b != episode_a
