"""Legacy fixture creation and non-destructive upgrade checks."""

from dataclasses import replace
from datetime import date
from uuid import UUID

import psycopg
import pytest

from pete_e.infrastructure.schema_migrations import upgrade_database, inspect_database
from tests.integration import test_provider_connections_integration as connection_tests
from tests.integration.test_provider_connections_integration import (
    binding,
    activate,
    PRINCIPAL,
)

from tests.archived_catalog import CATALOG_UUID

runtime = connection_tests.runtime

pytestmark = pytest.mark.integration
START = date(2026, 9, 7)
PAYLOAD = {
    "plan_id": 1,
    "week_number": 1,
    "days": [
        {
            "day_of_week": 1,
            "exercises": [
                {
                    "exercise": 615,
                    "sets": 3,
                    "reps": 5,
                    "target_weight_kg": 32.5,
                    "rir": 2,
                    "rest_seconds": 150,
                }
            ],
        }
    ],
}


def configured(runtime, profile, *, legacy=True, server=None, installation=None):
    with runtime.pool.connection() as conn:
        conn.execute(
            "INSERT INTO wger_exercise (id,uuid,name) VALUES (615,%s,'Synthetic catalog') ON CONFLICT (id) DO UPDATE SET uuid=EXCLUDED.uuid",
            (UUID(CATALOG_UUID),),
        )
    from pete_e.infrastructure.equipment_repository import update_inventory

    update_inventory(
        runtime.pool,
        principal=PRINCIPAL,
        profile_id=profile,
        expected_revision=0,
        inventory={
            CATALOG_UUID: {
                "kind": "bar",
                "empty": 20,
                "symmetric": True,
                "plates": [{"kg": 1.25, "quantity": 12}],
            }
        },
    )
    source = binding(profile, "wger", legacy=legacy)
    source = replace(
        source,
        server_url=server or source.server_url,
        installation_id=installation or source.installation_id,
    )
    credentials = dict(
        account_id=source.account_id,
        installation_id=str(source.installation_id),
        server_url=source.server_url,
        api_key="synthetic-key",
    )
    return activate(runtime, source, credentials)


def plan(runtime, profile):
    with runtime.pool.connection() as conn:
        return conn.execute(
            "INSERT INTO training_plans (start_date,weeks,is_active,profile_id) VALUES (%s,1,false,%s) RETURNING id",
            (START, profile),
        ).fetchone()[0]


def test_retained_history_empty_upgrade_and_no_adoption(disposable_database_factory):
    dsn = disposable_database_factory("13bretention")
    upgrade_database(dsn, target_revision="20260907_profile_provider_connections")
    with psycopg.connect(dsn) as conn:
        pid = conn.execute(
            "INSERT INTO training_plans(start_date,weeks,is_active) VALUES (%s,1,false) RETURNING id",
            (START,),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO wger_export_log(plan_id,week_number,payload_json,checksum,routine_id) VALUES (%s,1,'{}','retained',999)",
            (pid,),
        )
        before = conn.execute("SELECT * FROM wger_export_log").fetchall()
    upgrade_database(dsn)
    assert inspect_database(dsn).compatible
    assert upgrade_database(dsn).pending_revisions == ()
    with psycopg.connect(dsn) as conn:
        assert conn.execute("SELECT * FROM wger_export_log").fetchall() == before
        assert conn.execute(
            "SELECT profile_id FROM training_plans WHERE id=%s", (pid,)
        ).fetchone() == (None,)
        for table in (
            "wger_export_sources",
            "wger_export_intents",
            "wger_export_operations",
            "wger_export_objects",
            "wger_export_weeks",
        ):
            assert conn.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)
