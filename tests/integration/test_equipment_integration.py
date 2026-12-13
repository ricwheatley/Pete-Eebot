"""Disposable DB, real equipment workflow, synthetic Wger only."""

from copy import deepcopy
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest

from pete_e.application.services import WgerExportService
from pete_e.application.wger_export_state import ExportVerificationFailed
from pete_e.domain.equipment import EquipmentError
from pete_e.domain.morning_coach import DailyWgerAdjustment
from pete_e.infrastructure.equipment_repository import read_inventory, update_inventory
from pete_e.infrastructure.postgres_dal import PostgresDal
from pete_e.infrastructure.schema_migrations import upgrade_database
from tests.integration import test_profile_commands_integration as commands
from tests.integration import test_wger_exports_integration as exports
from tests.wger_export_support import CATALOG_UUID, WgerServer

runtime = exports.runtime
pytestmark = pytest.mark.integration
START = exports.START
PLAN = dict(
    start_date=START,
    weeks=1,
    plan_weeks=[
        dict(
            week_number=1,
            workouts=[
                dict(
                    exercise_id=615, day_of_week=1, target_weight_kg=33, sets=3, reps=5
                )
            ],
        )
    ],
)
FIXED = {CATALOG_UUID: dict(kind="dumbbell", weights=[25, 31.25, 40])}


def put(runtime, profile, revision, document):
    return update_inventory(
        runtime.pool,
        principal=exports.PRINCIPAL,
        profile_id=profile,
        expected_revision=revision,
        inventory=document,
    )


def test_overlapping_loads_activation_rollback_and_revocation(runtime):
    exports.configured(runtime, runtime.a)
    dal = PostgresDal(runtime.pool)
    from pete_e.infrastructure.rest_repository import read_policy, update_policy

    for owner, seconds in [(runtime.a, 91), (runtime.b, 125)]:
        update_policy(
            runtime.pool,
            principal=exports.PRINCIPAL,
            profile_id=owner,
            expected_revision=0,
            groups={"main": seconds},
            overrides={},
        )
    a = dal.save_full_plan_for_profile(runtime.a, PLAN)
    with pytest.raises(EquipmentError, match="Missing"):
        dal.save_full_plan_for_profile(runtime.b, PLAN)
    assert put(runtime, runtime.b, 0, FIXED) == put(runtime, runtime.b, 0, FIXED) == 1
    b = dal.save_full_plan_for_profile(runtime.b, PLAN)
    principal = commands.user(runtime, runtime.a)
    target = commands.target(runtime, profile=runtime.a, principal=principal)
    with runtime.pool.connection() as conn:
        conn.execute("UPDATE user_profiles SET is_default=false")
        conn.execute(
            "UPDATE user_profiles SET is_default=true WHERE id=%s", (runtime.b,)
        )
    repo = commands.CommandTargetRepository(runtime.pool)
    with repo.execution(target.id), runtime.pool.connection() as conn:
        assert read_inventory(conn, runtime.a)[1][CATALOG_UUID]["kind"] == "bar"
        with pytest.raises(EquipmentError):
            read_inventory(conn, runtime.b)
        assert dal.get_plan_week_rows(b, 1) == []
        assert read_policy(conn, runtime.a)[1] == {"main": 91}
        with pytest.raises(ValueError):
            read_policy(conn, runtime.b)
    with runtime.pool.connection() as conn:
        conn.execute(
            "DELETE FROM auth_user_profiles WHERE user_id=%s", (principal.user.id,)
        )
    with pytest.raises(commands.NotFoundError), repo.execution(target.id):
        pytest.fail("revoked execution")
    for profile, plan, kg in [(runtime.a, a, 32.5), (runtime.b, b, 31.25)]:
        stored = dal.get_plan_week_rows(plan, 1)[0]
        assert stored["target_weight_kg"] == kg
        assert stored["details"]["rest_policy"]["seconds"] == (
            91 if profile == runtime.a else 125
        )
        assert dal.get_plan_for_week_for_profile(profile, START)[1][0][6] == kg
        audit = stored["details"]["load_history"][0]
        assert audit["calculated_kg"] == "33" and audit["prescribed_kg"] == kg
        assert (
            dal.get_plan_decision_trace(plan, 1)[-1]["payload"]["loads"][0][
                "prescribed_kg"
            ]
            == kg
        )
    with pytest.raises(EquipmentError):
        put(runtime, runtime.b, 0, {})
    with pytest.raises(EquipmentError):
        put(runtime, runtime.b, 1, {str(uuid4()): dict(kind="none")})
    with pytest.raises(PermissionError):
        update_inventory(
            runtime.pool,
            principal=principal,
            profile_id=runtime.b,
            expected_revision=1,
            inventory={},
        )
    invalid = deepcopy(PLAN)
    invalid["plan_weeks"][0]["workouts"].append(
        dict(day_of_week=2, exercise_id=999999, target_weight_kg=21)
    )
    with pytest.raises(EquipmentError):
        dal.save_full_plan_for_profile(runtime.b, invalid)
    assert dal.get_effective_active_plan_for_profile(runtime.b)["id"] == b
    with runtime.pool.connection() as conn:
        assert read_inventory(conn, runtime.b) == (1, FIXED)
    assert PLAN["plan_weeks"][0]["workouts"][0]["target_weight_kg"] == 33


def test_wire_adjustment_recheck_and_exact_recovery(runtime):
    source = exports.configured(runtime, runtime.a)
    dal = PostgresDal(runtime.pool)
    pid = dal.save_full_plan_for_profile(runtime.a, PLAN)
    server = WgerServer()
    client = runtime.service.client("wger", profile_id=runtime.a)
    client._request_once = server.send
    service = WgerExportService(dal, client, validation_service=SimpleNamespace())
    args = dict(plan_id=pid, week_number=1, start_date=START)
    preview = service.export_plan_week(
        **args,
        dry_run=True,
        validation_decision=SimpleNamespace(),
        daily_adjustment=DailyWgerAdjustment(
            1, "mild", 0.95, 1, 0, adjust_strength=True
        ),
    )
    entry = preview["payload"]["days"][0]["exercises"][0]
    assert entry["target_weight_kg"] == 30
    assert Decimal(entry["daily_load"]["calculated_kg"]) == Decimal("30.875")
    assert entry["export_load"]["prescribed_kg"] == 30
    assert not server.writes()
    server.alter_read = (
        lambda kind, row: {**row, "value": "999"} if kind == "weight-config" else row
    )
    with pytest.raises(ExportVerificationFailed):
        service.replace_stored_plan_week(**args, request_key="frozen")
    writes = server.writes()
    assert [body["value"] for _, kind, body in writes if kind == "weight-config"] == [
        "32.5"
    ]
    server.alter_read = None
    with runtime.pool.connection() as conn:
        original = read_inventory(conn, runtime.a)[1]
    put(runtime, runtime.a, 1, FIXED)
    with pytest.raises(EquipmentError):
        service.replace_stored_plan_week(**args, request_key="frozen")
    assert server.writes() == writes
    put(runtime, runtime.a, 2, original)
    result = service.replace_stored_plan_week(**args, request_key="frozen")
    assert result == service.replace_stored_plan_week(**args, request_key="frozen")
    assert len([w for w in server.writes() if w[0] == "POST"]) == len(writes)
    intent = exports.PostgresWgerExportRepository(runtime.pool).current(source, START)
    frozen = intent["payload"]["days"][0]["exercises"][0]
    assert frozen["export_load"]["revision"] == 1
    assert frozen["details"]["load_history"][0]["calculated_kg"] == "33"
    put(runtime, runtime.a, 3, {})
    with pytest.raises(EquipmentError):
        service.replace_stored_plan_week(**args)
    assert dal.get_plan_week_rows(pid, 1)[0]["target_weight_kg"] == 32.5


def test_upgrade_retention_constraints_and_transaction_rollback(
    disposable_database_factory,
):
    dsn = disposable_database_factory("equipment")
    upgrade_database(dsn, target_revision="20260910_explicit_profile_commands")
    with psycopg.connect(dsn) as conn:
        owner = conn.execute(
            "SELECT id FROM user_profiles WHERE is_default"
        ).fetchone()[0]
        pid = conn.execute(
            "INSERT INTO training_plans(start_date,weeks,profile_id) VALUES (%s,1,%s) RETURNING id",
            (START, owner),
        ).fetchone()[0]
        before = conn.execute(
            "SELECT * FROM training_plans WHERE id=%s", (pid,)
        ).fetchone()
    assert upgrade_database(dsn).compatible
    assert upgrade_database(dsn).pending_revisions == ()
    with psycopg.connect(dsn) as conn:
        assert (
            conn.execute("SELECT * FROM training_plans WHERE id=%s", (pid,)).fetchone()
            == before
        )
        assert read_inventory(conn, owner) == (0, {})
        insert = "INSERT INTO profile_equipment(profile_id,revision,inventory,actor) VALUES (%s,%s,%s,'operator')"
        for data in [
            (owner, 0, "{}"),
            (owner, 1, "[]"),
            (-1, 1, "{}"),
            (owner, 1, "{}"),
        ]:
            with pytest.raises(psycopg.IntegrityError), conn.transaction():
                conn.execute(insert, (owner, 1, "{}"))
                conn.execute(insert, data)
            assert read_inventory(conn, owner) == (0, {})
        conn.execute(insert, (owner, 1, "{}"))
        for sql in [
            "DELETE FROM profile_equipment",
            "UPDATE profile_equipment SET revision=2",
        ]:
            with pytest.raises(psycopg.errors.RaiseException), conn.transaction():
                conn.execute(sql)
        assert read_inventory(conn, owner) == (1, {})


def test_generated_assessment_and_deadlift_wire(runtime, monkeypatch):
    from pete_e.application.composition import provide_plan_service
    from pete_e.domain import schedule_rules
    from pete_e.domain.prescription_validation import calculate_target_weight
    from pete_e.infrastructure.command_target_repository import CommandTargetRepository

    exports.configured(runtime, runtime.a)
    dal = PostgresDal(runtime.pool)
    server = WgerServer()
    with runtime.pool.connection() as conn:
        conn.execute("""INSERT INTO wger_exercise(id,uuid,name)
            SELECT i,gen_random_uuid(),'Synthetic '||i FROM generate_series(1,2000) i
            ON CONFLICT(id) DO NOTHING""")
        catalog = conn.execute("SELECT id,uuid FROM wger_exercise").fetchall()
        bar = read_inventory(conn, runtime.a)[1][CATALOG_UUID]
    for ex, identity in catalog:
        server.objects["exercise", ex] = dict(id=ex, uuid=str(identity))
    inventory = {
        str(identity): bar
        for ex, identity in catalog
        if ex in schedule_rules.LIFT_CODE_BY_ID
    }
    put(runtime, runtime.a, 1, inventory)

    # This isolated synthetic TM port still goes through both generation gates.
    def maxima(owner):
        return [
            dict(
                profile_id=owner,
                ownership_source="profile",
                source_assessment_id=uuid4(),
                lift_code=code,
                tm_kg=110 / 3 if code == "deadlift" else 35,
            )
            for code in schedule_rules.LIFT_CODE_BY_ID.values()
        ]

    monkeypatch.setattr(dal, "get_training_max_evidence_for_profile", maxima)
    command = commands.target(runtime, profile=runtime.a, operation="plan")
    service = provide_plan_service(dal=dal)
    with CommandTargetRepository(runtime.pool).execution(command.id):
        pid = service.create_and_persist_strength_test_week(START)
    rows = dal.get_plan_week_rows(pid, 1)
    deadlift = next(r for r in rows if r["exercise_id"] == schedule_rules.DEADLIFT_ID)
    assert deadlift["target_weight_kg"] == 32.5
    assert deadlift["details"]["rest_policy"]["group"] == "main"
    assert float(
        deadlift["details"]["load_history"][0]["calculated_kg"]
    ) == pytest.approx(33)
    assert calculate_target_weight(35, 85, legacy_grid=False) == 29.75
    client = runtime.service.client("wger", profile_id=runtime.a)
    client._request_once = server.send
    WgerExportService(dal, client).replace_stored_plan_week(
        plan_id=pid, week_number=1, start_date=START
    )
    slot = next(
        row["id"]
        for (kind, _), row in server.objects.items()
        if kind == "slot-entry" and row["exercise"] == schedule_rules.DEADLIFT_ID
    )
    assert [
        row["value"]
        for (kind, _), row in server.objects.items()
        if kind == "weight-config" and row["slot_entry"] == slot
    ] == ["32.5"]
    put(runtime, runtime.a, 2, {})
    with CommandTargetRepository(runtime.pool).execution(command.id):
        assert service.create_and_persist_strength_test_week(START) == pid


def test_local_operator_round_trip_and_serialized_replacement(
    runtime, tmp_path, monkeypatch
):
    import json
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from typer.testing import CliRunner
    from pete_e.cli import equipment

    exports.configured(runtime, runtime.a)
    monkeypatch.setattr(equipment, "get_pool", lambda: runtime.pool)
    runner = CliRunner()
    result = runner.invoke(equipment.app, ["show", "--profile-id", str(runtime.a)])
    assert result.exit_code == 0, result.output
    request = json.loads(result.output)
    assert request["profile_id"] == runtime.a and request["expected_revision"] == 1
    request["inventory"] = FIXED
    path = tmp_path / "equipment.json"
    path.write_text(json.dumps(request))
    for _ in range(2):
        result = runner.invoke(equipment.app, ["replace", str(path)])
        assert result.exit_code == 0 and "revision 2" in result.output
    started = Event()

    def change():
        started.set()
        return put(runtime, runtime.a, 2, {})

    client = runtime.service.client("wger", profile_id=runtime.a)
    with ThreadPoolExecutor() as workers:
        with client._connection_access.lease():
            pending = workers.submit(change)
            assert started.wait(3)
            assert put(runtime, runtime.b, 0, FIXED) == 1
            assert not pending.done()
        assert pending.result(timeout=5) == 3
    with runtime.pool.connection() as conn:
        assert read_inventory(conn, runtime.a) == (3, {})
        assert read_inventory(conn, runtime.b) == (1, FIXED)
        conn.execute(
            "UPDATE user_profiles SET is_active=false,is_default=false WHERE id=%s",
            (runtime.a,),
        )
    with pytest.raises(EquipmentError):
        put(runtime, runtime.a, 3, FIXED)
