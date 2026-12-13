"""Production persistence and v2 journal with synthetic provider responses."""

import json
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from typer.testing import CliRunner

from pete_e.application.services import WgerExportService
from pete_e.application.wger_export_state import ExportVerificationFailed
from pete_e.cli import rest
from pete_e.domain.morning_coach import DailyWgerAdjustment
from pete_e.infrastructure.postgres_dal import PostgresDal
from pete_e.infrastructure.rest_repository import read_policy, update_policy
from pete_e.infrastructure.schema_migrations import upgrade_database
from tests.integration import test_equipment_integration as equipment
from tests.wger_export_support import CATALOG_UUID, WgerServer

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


def test_rest_wire_failure_and_frozen_replay(runtime):
    source = equipment.exports.configured(runtime, runtime.a)
    dal = PostgresDal(runtime.pool)
    put(
        runtime, runtime.a, 0, {"main": 178, "warmup": 0}, {CATALOG_UUID: {"main": 199}}
    )
    plan = dict(
        start_date=START,
        weeks=1,
        plan_weeks=[
            dict(
                week_number=1,
                workouts=[
                    dict(
                        exercise_id=615,
                        day_of_week=1,
                        sets=3,
                        reps=5,
                        target_weight_kg=33,
                        details={"rest_group": group},
                        comment="Core",
                    )
                    for group in ("warmup", "main")
                ],
            )
        ],
    )
    pid = dal.save_full_plan_for_profile(runtime.a, plan)
    server = WgerServer()
    client = runtime.service.client("wger", profile_id=runtime.a)
    client._request_once = server.send
    service = WgerExportService(dal, client, validation_service=SimpleNamespace())
    args = dict(plan_id=pid, week_number=1, start_date=START)

    def preview():
        result = service.export_plan_week(
            **args,
            dry_run=True,
            force_overwrite=True,
            validation_decision=SimpleNamespace(),
            daily_adjustment=DailyWgerAdjustment(
                1, "mild", 0.95, 0.7, 0, adjust_strength=True
            ),
        )
        return [
            (e.get("entry_type"), e["rest_seconds"], e["sets"])
            for e in result["payload"]["days"][0]["exercises"]
        ]

    assert preview() == [("warmup", 0, 2), (None, 199, 2)]
    assert not server.writes()
    server.alter_read = (
        lambda kind, row: dict(row, value=1) if kind == "rest-config" else row
    )
    with pytest.raises(ExportVerificationFailed, match="rest-config"):
        service.replace_stored_plan_week(**args, request_key="first")
    repo = equipment.exports.PostgresWgerExportRepository(runtime.pool)
    assert repo.current(source, START) is None

    def requests():
        return [
            body
            for method, path, body in server.calls
            if method == "POST" and path == "rest-config"
        ]

    assert requests() == [
        dict(slot_entry=i, iteration=1, operation="r", step="na", repeat=False, value=v)
        for i, v in enumerate([0, 199], 1)
    ]
    put(runtime, runtime.a, 1, {"main": 130, "warmup": 10})
    server.alter_read = (
        lambda kind, row: dict(row, value=str(row["value"]))
        if kind == "rest-config"
        else row
    )
    with pytest.raises(ExportVerificationFailed, match="rest-config"):
        service.replace_stored_plan_week(**args, request_key="first")
    assert repo.current(source, START) is None
    server.alter_read = None
    result = service.replace_stored_plan_week(**args, request_key="first")
    assert result == service.replace_stored_plan_week(**args, request_key="first")
    assert len(requests()) == 2
    assert preview() == [("warmup", 0, 2), (None, 199, 2)]
    dal.apply_plan_adjustment(
        plan_id=pid,
        week_number=1,
        week_start_date=START,
        policy_version="w05",
        source_data_hash="a" * 64,
        baseline_prescription_hash="b" * 64,
        set_multiplier=0.7,
        rir_increment=1,
        source_summary={},
        decision_payload={},
    )
    assert [
        (r["sets"], r["details"]["rest_policy"]["seconds"])
        for r in dal.get_plan_week_rows(pid, 1)
    ] == [(2, 0), (2, 199)]
    service.replace_stored_plan_week(**args, request_key="second")
    assert [r["value"] for r in requests()] == [0, 199, 0, 199]
    new = dal.save_full_plan_for_profile(runtime.a, plan)
    assert [
        r["details"]["rest_policy"]["seconds"] for r in dal.get_plan_week_rows(new, 1)
    ] == [10, 130]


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
