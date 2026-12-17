from __future__ import annotations

from contextlib import contextmanager
from datetime import date
from uuid import uuid4

import psycopg
import pytest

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

        def maximum(profile_id, code, weight, measured):
            postgres_connection.execute(
                """INSERT INTO training_max(profile_id,lift_code,tm_kg,measured_at,source)
                     VALUES (%s,%s,%s,%s,'synthetic')""",
                (profile_id, code, weight, measured),
            )

        for code, weight in {**legacy_values, "bench": 82.5}.items():
            maximum(None, code, weight, date(2026, 8, 23))
        maximum(profile_a, "bench", 102.5, date(2026, 8, 22))
        maximum(profile_b, "bench", 70, date(2026, 8, 22))
        for owner, measured in (
            (None, date(2026, 8, 23)),
            (profile_a, date(2026, 8, 22)),
        ):
            with pytest.raises(
                psycopg.errors.UniqueViolation
            ), postgres_connection.transaction():
                maximum(owner, "bench", 999, measured)

        assert dal.get_latest_training_maxes() == {
            **legacy_values,
            "bench": 82.5,
        }
        assert dal.get_latest_training_maxes_for_profile(profile_a) == {}
        assert dal.get_latest_training_maxes_for_profile(profile_b) == {}
        assert dal.get_latest_training_max_sources_for_profile(profile_a) == {}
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

        def result(owner, plan):
            postgres_connection.execute(
                """INSERT INTO strength_test_result
                (profile_id,plan_id,week_number,lift_code,test_date,test_reps,test_weight_kg,e1rm_kg,tm_kg)
                VALUES (%(profile_id)s,%(plan_id)s,%(week_number)s,%(lift_code)s,%(test_date)s,
                %(test_reps)s,%(test_weight_kg)s,%(e1rm_kg)s,%(tm_kg)s)""",
                dict(profile_id=owner, **_result_values(plan)),
            )

        result(profile_a, plan_a)
        assert postgres_connection.execute(
            """
            SELECT count(*), min(profile_id)
            FROM strength_test_result
            WHERE plan_id = %s
            """,
            (plan_a,),
        ).fetchone() == (1, profile_a)
        with pytest.raises(
            psycopg.errors.UniqueViolation
        ), postgres_connection.transaction():
            result(None, plan_a)
        result(profile_b, plan_b)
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
                maximum(9_999_999_999, "bench", 100, date(2026, 8, 24))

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
        assert dal.get_latest_training_maxes_for_profile(profile_b) == {}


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


def test_historical_assessment_retains_linkage_without_recomputation(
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

        assert dal.get_strength_assessment_plan_context(profile_a, legacy_plan) is None
        assert dal.get_strength_assessment_plan_context(profile_b, plan_a) is None
        assert dal.get_latest_training_maxes_for_profile(profile_a) == {}
        assert dal.get_latest_training_maxes_for_profile(profile_b) == {}
        assert postgres_connection.execute(
            "SELECT count(*) FROM strength_test_result WHERE plan_id=%s", (plan_a,)
        ).fetchone() == (0,)

        record = dal.get_strength_assessment_plan_context(profile_a, plan_a)
        assert record["plan_profile_id"] == record["episode_profile_id"] == profile_a
        assert record["episode_id"] == episode_a != episode_b
        assert record["stage_id"] == stage_a
        assert not hasattr(dal, "persist_managed_strength_assessment")
