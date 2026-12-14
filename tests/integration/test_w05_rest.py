"""Production persistence and v2 journal with synthetic provider responses."""

import json
from uuid import uuid4

import psycopg
import pytest
from typer.testing import CliRunner

from pete_e.cli import rest
from pete_e.infrastructure.rest_repository import read_policy, update_policy
from pete_e.infrastructure.schema_migrations import upgrade_database
from tests.integration import test_equipment_integration as equipment

runtime = equipment.runtime
START = equipment.START
pytestmark = pytest.mark.integration


def put(runtime, owner, revision, groups, overrides=None):
    return update_policy(
        runtime.pool,
        principal=equipment.exports.PRINCIPAL,
        profile_id=owner,
        expected_revision=revision,
        groups=groups,
        overrides=overrides or {},
    )




def test_local_policy_edits(runtime, monkeypatch, tmp_path):
    monkeypatch.setattr(rest, "get_pool", lambda: runtime.pool)
    runner = CliRunner()
    request = json.loads(
        runner.invoke(rest.app, ["show", "--profile-id", str(runtime.a)]).output
    )
    assert request == dict(
        profile_id=runtime.a, expected_revision=0, groups={}, overrides={}
    )
    request["groups"] = {"assistance": 74}
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(request))
    for _ in range(2):
        assert "revision 1" in runner.invoke(rest.app, ["replace", str(path)]).output
    with pytest.raises(ValueError, match="Stale"):
        put(runtime, runtime.a, 0, {})
    with pytest.raises(ValueError, match="Unknown"):
        put(runtime, runtime.a, 1, {}, {str(uuid4()): {"main": 3}})
    with runtime.pool.connection() as conn:
        assert read_policy(conn, runtime.b) == (0, {}, {})
        assert read_policy(conn, runtime.a) == (1, {"assistance": 74}, {})
        for statement in [
            "DELETE FROM profile_rest_policy",
            "UPDATE profile_rest_policy SET revision=2",
        ]:
            with pytest.raises(psycopg.errors.RaiseException), conn.transaction():
                conn.execute(statement)


def test_w04_upgrade_and_transaction_rollback(disposable_database_factory):
    dsn = disposable_database_factory("w05")
    upgrade_database(dsn, target_revision="20261213_w04_performance")
    with psycopg.connect(dsn) as conn:
        owner = conn.execute(
            "SELECT id FROM user_profiles WHERE is_default"
        ).fetchone()[0]
        for profile in [None, owner]:
            pid = conn.execute(
                "INSERT INTO training_plans(start_date,weeks,profile_id) VALUES (%s,1,%s) RETURNING id",
                (START, profile),
            ).fetchone()[0]
            week = conn.execute(
                "INSERT INTO training_plan_weeks(plan_id,week_number) VALUES (%s,1) RETURNING id",
                (pid,),
            ).fetchone()[0]
            conn.execute(
                "INSERT INTO training_plan_workouts(week_id,day_of_week,sets,baseline_sets,reps) VALUES (%s,1,2,2,8)",
                (week,),
            )
        query = "SELECT * FROM training_plan_workouts ORDER BY id"
        before = conn.execute(query).fetchall()
    assert upgrade_database(dsn).compatible
    assert not upgrade_database(dsn).pending_revisions
    with psycopg.connect(dsn) as conn:
        insert = "INSERT INTO profile_rest_policy(profile_id,revision,groups_map,overrides,actor) VALUES (%s,1,%s,'{}','test')"
        for profile, groups in [
            (-1, "{}"),
            (owner, '{"main":1801}'),
            (owner, '{"bad":1}'),
        ]:
            with pytest.raises(psycopg.IntegrityError), conn.transaction():
                conn.execute(insert, (profile, groups))
        with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
            conn.execute(insert, (owner, "{}"))
            conn.execute(
                """UPDATE training_plan_workouts SET details='{"rest_policy":{"group":"main","seconds":-1}}'"""
            )
        assert conn.execute(query).fetchall() == before
        assert read_policy(conn, owner) == (0, {}, {})
