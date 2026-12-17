from __future__ import annotations

from datetime import date
from pathlib import Path

import psycopg
import pytest



pytestmark = pytest.mark.integration


def test_migration_backfills_existing_effective_values_as_initial_baseline(
    postgres_test_dsn: str,
) -> None:
    migration = Path(
        "pete_e/migrations/20260820_add_readiness_adjustment_idempotency.sql"
    ).read_text(encoding="utf-8")
    with psycopg.connect(postgres_test_dsn, autocommit=True) as connection:
        connection.execute("DELETE FROM training_plans")
        connection.execute("DROP TABLE plan_readiness_adjustments CASCADE")
        connection.execute(
            "ALTER TABLE training_plan_weeks DROP COLUMN IF EXISTS effective_readiness_adjustment_id"
        )
        connection.execute(
            """
            ALTER TABLE training_plan_workouts
                DROP COLUMN baseline_sets,
                DROP COLUMN baseline_rir;
            """
        )
        plan_id = connection.execute(
            """
            INSERT INTO training_plans (start_date, weeks, is_active)
            VALUES (%s, 1, true)
            RETURNING id;
            """,
            (date(2026, 8, 17),),
        ).fetchone()[0]
        week_id = connection.execute(
            """
            INSERT INTO training_plan_weeks (plan_id, week_number)
            VALUES (%s, 1)
            RETURNING id;
            """,
            (plan_id,),
        ).fetchone()[0]
        workout_id = connection.execute(
            """
            INSERT INTO training_plan_workouts (
                week_id, day_of_week, sets, reps, rir, is_cardio
            )
            VALUES (%s, 1, 3, 5, 4, false)
            RETURNING id;
            """,
            (week_id,),
        ).fetchone()[0]
        placeholder_id = connection.execute(
            """
            INSERT INTO training_plan_workouts (
                week_id, day_of_week, sets, reps, rir, is_cardio, comment
            )
            VALUES (%s, 2, 0, 0, NULL, false, 'Rest day')
            RETURNING id;
            """,
            (week_id,),
        ).fetchone()[0]

        connection.execute(migration)
        row = connection.execute(
            """
            SELECT sets, baseline_sets, rir, baseline_rir
            FROM training_plan_workouts
            WHERE id = %s;
            """,
            (workout_id,),
        ).fetchone()
        placeholder = connection.execute(
            """
            SELECT sets, baseline_sets, rir, baseline_rir
            FROM training_plan_workouts
            WHERE id = %s;
            """,
            (placeholder_id,),
        ).fetchone()

    assert row == (3, 3, 4.0, 4.0)
    assert placeholder == (0, 0, None, None)
