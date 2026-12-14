"""An upgraded warehouse can retain contradictory history without granting access."""

from datetime import date

import psycopg
import pytest
from psycopg_pool import ConnectionPool

from pete_e.application.composition import provide_metrics_service
from pete_e.domain.auth import trusted_profile_reader
from pete_e.infrastructure.postgres_dal import PostgresDal
from pete_e.infrastructure.schema_migrations import load_manifest, upgrade_database

pytestmark = pytest.mark.integration


def test_upgrade_and_retry_keep_warehouse_out_of_profile_reads(
    disposable_database_factory,
):
    dsn = disposable_database_factory("retirement")
    day = date(2026, 9, 1)
    upgrade_database(dsn, target_revision="20260909_scoped_strength_completion")
    with psycopg.connect(dsn) as conn:
        first = conn.execute(
            "SELECT id FROM user_profiles WHERE is_default"
        ).fetchone()[0]
        second = conn.execute(
            "INSERT INTO user_profiles(slug,display_name) VALUES ('second','Second') RETURNING id"
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO training_cycle(start_date,current_week,current_block) VALUES (%s,8,2)",
            (day,),
        )
        conn.execute(
            "INSERT INTO training_blocks(start_date,end_date,block_index) VALUES (%s,%s,3)",
            (day, day),
        )
        conn.execute(
            "INSERT INTO daily_summary(date,weight_kg) VALUES (%s,199)", (day,)
        )
        conn.execute(
            "INSERT INTO body_age_daily(date,body_age_years) VALUES (%s,99)", (day,)
        )
        conn.execute(
            "INSERT INTO training_plans(start_date,weeks) VALUES (%s,4)", (day,)
        )
        for owner, value in ((None, 180), (first, 70), (second, 80)):
            conn.execute(
                "INSERT INTO withings_daily(date,profile_id,weight_kg) VALUES (%s,%s,%s)",
                (day, owner, value),
            )

    for owner, weight in ((first, 70), (second, 80)):
        upgrade_database(dsn)
        with ConnectionPool(dsn, open=False) as pool:
            with pool.connection() as conn:
                conn.execute(
                    "UPDATE user_profiles SET is_default=false WHERE is_default"
                )
                conn.execute(
                    "UPDATE user_profiles SET is_default=true WHERE id=%s", (owner,)
                )
                assert conn.execute(
                    "SELECT current_week FROM training_cycle"
                ).fetchall() == [(8,)]
                assert conn.execute(
                    "SELECT block_index FROM training_blocks"
                ).fetchall() == [(3,)]
                assert conn.execute(
                    "SELECT weight_kg FROM daily_summary"
                ).fetchall() == [(199,)]
                assert conn.execute(
                    "SELECT body_age_years FROM body_age_daily"
                ).fetchall() == [(99,)]
                assert conn.execute(
                    "SELECT count(*) FROM petee_schema_migrations"
                ).fetchone() == (len(load_manifest()),)
            dal = PostgresDal(pool)
            assert (
                dal.get_health_history_for_profile(None, day, day)[0]["weight_kg"]
                == 180
            )
            assert dal.get_active_plan()["profile_id"] is None
            service = provide_metrics_service(dal=dal)
            for _ in range(2):
                state = service.coach_state(
                    day.isoformat(), principal=trusted_profile_reader("retirement-test")
                )
                assert state["profile"]["id"] == owner
                assert state["baselines"]["weight_avg_7d_kg"] == weight
                assert state["plan_context"]["active_plan"] is None
                assert state["goal_state"]["performance_anchors"] == {}
                assert (
                    dal.get_health_history_for_profile(owner, day, day)[0]["weight_kg"]
                    == weight
                )
