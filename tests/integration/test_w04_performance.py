"""Exercise real journal, plan, source lease and evidence with synthetic v2 responses."""

from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest

from pete_e.application.services import WgerExportService
from pete_e.application.wger_export_state import ExportVerificationFailed
from pete_e.domain.exercise_performance import ExercisePerformance
from pete_e.domain.provider_connection import ConnectionUnavailable
from pete_e.domain.strength_facts import muscle_volume, repetition_facts
from pete_e.infrastructure.postgres_dal import PostgresDal
from pete_e.infrastructure.schema_migrations import upgrade_database
from pete_e.infrastructure.wger_workout_ingestor import WgerWorkoutLogIngestor
from pete_e.infrastructure.wger_evidence_repository import (
    PostgresWgerEvidenceRepository,
)
from tests.integration import test_equipment_integration as equipment
from tests.wger_export_support import CATALOG_UUID, WgerServer

runtime = equipment.runtime
START = equipment.START
pytestmark = pytest.mark.integration


def test_loggable_entries_seconds_and_recovery(runtime):
    binding = equipment.exports.configured(runtime, runtime.a)
    dal = PostgresDal(runtime.pool)
    server = WgerServer()
    uuids = {615: CATALOG_UUID, **{i: str(uuid4()) for i in range(801, 805)}}
    with runtime.pool.connection() as conn:
        for ex, key in uuids.items():
            if ex != 615:
                conn.execute(
                    "INSERT INTO wger_exercise(id,uuid,name) VALUES (%s,%s,'Same label')",
                    (ex, key),
                )
                server.objects["exercise", ex] = dict(id=ex, uuid=key)
    for ex, kind, unit, load, laterality, rep in [
        (615, "weighted_repetitions", "repetitions", "kg", "unilateral", "per_side"),
        (801, "duration_hold", "seconds", "none", "bilateral", "not_applicable"),
        (802, "bodyweight_repetitions", "repetitions", "kg", "alternating", "total"),
        (803, "weighted_hold", "seconds", "kg", "bilateral", "not_applicable"),
        (804, "time_activity", "seconds", "none", "alternating", "not_applicable"),
    ]:
        dal.save_exercise_performance_metadata(
            ExercisePerformance(uuids[ex], kind, unit, load, laterality, rep, "review")
        )
    from pete_e.infrastructure.rest_repository import update_policy

    update_policy(
        runtime.pool,
        principal=equipment.exports.PRINCIPAL,
        profile_id=runtime.a,
        expected_revision=0,
        groups={"main": 123},
        overrides={uuids[801]: {"assistance": 31}},
    )
    equipment.put(
        runtime,
        runtime.a,
        1,
        {uuids[ex]: dict(kind="dumbbell", weights=[8, 10, 12]) for ex in [615, 803]},
    )
    workouts = [
        dict(
            exercise_id=ex,
            day_of_week=1,
            sets=3,
            reps=reps,
            target_weight_kg=kg,
            details=dict(duration_seconds=seconds) if seconds else {},
            comment="right 90 kg",
        )
        for ex, reps, kg, seconds in [
            (615, 8, 11, None),
            (801, None, None, 30),
            (801, None, None, 60),
            (802, 9, 0, None),
            (803, None, 11, 45),
            (804, None, None, 90),
        ]
    ]
    pid = dal.save_full_plan_for_profile(
        runtime.a,
        dict(
            start_date=START,
            weeks=1,
            plan_weeks=[dict(week_number=1, workouts=workouts)],
        ),
    )
    rows = dal.get_plan_week_rows(pid, 1)
    assert [
        r["details"]["duration_seconds"] for r in rows if r["exercise_id"] == 801
    ] == [30, 60]
    assert (
        len(dal.get_plan_decision_trace(pid, 1)[-1]["payload"]["performance_targets"])
        == 6
    )
    assert (
        muscle_volume(rows, {615: {1: 1}}, planned=True)[0]["target_volume_kg"] == 480
    )
    units = [
        dict(id=41, name="Repetitions", unit_type="REPETITIONS"),
        dict(id=43, name="s", unit_type="TIME", multiplier=1),
        dict(id=44, name="min", unit_type="TIME", multiplier=60),
    ]
    logs = []

    def send(method, url, **kwargs):
        for path, items in [
            ("setting-repetitionunit", units),
            ("setting-weightunit", [dict(id=51, name="kg")]),
            ("workoutlog", logs),
        ]:
            if method == "GET" and f"/{path}/" in url:
                return dict(results=items, next=None)
        return server.send(method, url, **kwargs)

    client = runtime.service.client("wger", profile_id=runtime.a)
    client._request_once = send
    service = WgerExportService(dal, client, validation_service=SimpleNamespace())
    args = dict(plan_id=pid, week_number=1, start_date=START, request_key="performance")
    from pete_e.domain.morning_coach import DailyWgerAdjustment

    preview = service.export_plan_week(
        **args,
        dry_run=True,
        validation_decision=SimpleNamespace(),
        daily_adjustment=DailyWgerAdjustment(
            1, "mild", 0.9, 0.7, 0, adjust_strength=True
        ),
    )
    effective = preview["payload"]["days"][0]["exercises"]
    assert {e["sets"] for e in effective} == {2}
    assert [e["rest_seconds"] for e in effective if e["exercise"] == 615] == [123, 123]
    assert [
        (e["side"], e["target_weight_kg"]) for e in effective if e["exercise"] == 615
    ] == [("left", 8), ("right", 8)]
    assert [e["duration_seconds"] for e in effective if e["exercise"] == 801] == [
        30,
        60,
    ]
    assert next(e["target_weight_kg"] for e in effective if e["exercise"] == 802) == 0
    assert not server.writes()
    server.alter_read = (
        lambda kind, row: {**row, "repetition_unit": 1} if kind == "slot-entry" else row
    )
    with pytest.raises(ExportVerificationFailed):
        service.replace_stored_plan_week(**args)
    writes = server.writes()
    units[1]["id"] = 71
    with pytest.raises(ConnectionUnavailable):
        service.replace_stored_plan_week(**args)
    assert server.writes() == writes
    units[1]["id"] = 43
    server.alter_read = None
    result = service.replace_stored_plan_week(**args)
    assert result == service.replace_stored_plan_week(**args)
    assert [w for w in server.writes() if w[0] == "POST"] == writes
    entries = [
        value for (kind, _), value in server.objects.items() if kind == "slot-entry"
    ]
    assert len(entries) == 7

    def configs(slot):
        return {
            kind: float(value["value"])
            for (kind, _), value in server.objects.items()
            if value.get("slot_entry") == slot
        }

    for e in entries:
        slot = e["id"]
        ex = e["exercise"]
        config = configs(slot)
        assert config["sets-config"] == 3
        if ex in (615, 801):
            assert config["rest-config"] == (123 if ex == 615 else 31)
        assert e["repetition_unit"] == (41 if ex in (615, 802) else 43)
        if ex in (615, 803):
            assert e["weight_unit"] == 51 and config["weight-config"] == 10
        else:
            assert "weight-config" not in config
        amount = config["repetitions-config"]
        if ex == 615:
            assert amount == 8
        if ex == 802:
            assert amount == 9
        for _ in range(3):
            logs.append(
                dict(
                    id=len(logs) + 1,
                    exercise=ex,
                    slot_entry=slot,
                    session=1,
                    date=START.isoformat(),
                    repetitions=1 if amount == 60 else amount,
                    repetitions_unit=44 if amount == 60 else e["repetition_unit"],
                    weight=config.get("weight-config", 0),
                    weight_unit=51,
                )
            )
    assert [
        configs(e["id"])["repetitions-config"] for e in entries if e["exercise"] == 801
    ] == [30, 60]
    ingestor = WgerWorkoutLogIngestor(repository=dal, client=client)
    response = ingestor.ingest(start_date=START, end_date=START)
    assert response.success, response.error
    assert response.summary.timed == 12
    repo = PostgresWgerEvidenceRepository(runtime.pool)

    def facts(ids):
        return repetition_facts(
            repo.read(binding, exercise_ids=ids, start_date=START, end_date=START)
        )

    from pete_e.infrastructure.command_target_repository import retained_wger_import

    before = facts([801])["coverage"]
    assert (
        retained_wger_import(
            runtime.pool, binding, response.summary.import_id, START, START
        ).summary
        == response.summary
    )
    assert facts([801])["coverage"] == before
    with pytest.raises(ValueError):
        repo.read(
            binding, exercise_ids=[801], start_date=START, end_date=START
        ).lift_history()
    paired = facts([615])
    assert paired["workload_kg"] == 480
    assert [r["prescribed_side"] for r in paired["performance_outcomes"]] == [
        "left"
    ] * 3 + ["right"] * 3
    timed = facts([801, 803, 804])
    assert timed["observed_duration_seconds"] == 675
    assert timed["workload_kg"] is None and not timed["workouts"]
    assert sorted(
        r["duration_seconds"] for r in timed["performance_outcomes"]
    ) == sorted([30, 60, 45, 90] * 3)
    assert facts([802])["workouts"][0]["reps"] == 27
    assert facts(list(uuids))["load_status"] == "partial"
    unmatched = next(log for log in logs if log["exercise"] == 615)
    plank = next(log for log in logs if log["exercise"] == 801)
    logs[:] = [dict(plank, repetitions_unit=41), dict(plank, id=900, repetitions=None)]
    gaps = ingestor.ingest(start_date=START, end_date=START)
    assert gaps.success and [o.reason for o in gaps.summary.omissions] == [
        "rule_mismatch",
        "repetitions_missing",
    ]
    assert facts([801])["workload_kg"] is None
    logs[:] = [
        dict(
            unmatched,
            slot_entry=999,
            comment="left",
            weight=None,
        )
    ]
    assert ingestor.ingest(start_date=START, end_date=START).success
    unknown = facts([615])
    assert unknown["workload_kg"] is None and not unknown["performance_outcomes"][
        0
    ].get("prescribed_side")


def test_upgrade_preserves_reps_and_rolls_back_invalid_dimension(
    disposable_database_factory,
):
    dsn = disposable_database_factory("w04")
    upgrade_database(dsn, target_revision="20261213_profile_equipment")
    with psycopg.connect(dsn) as conn:
        pid = conn.execute(
            "INSERT INTO training_plans(start_date,weeks) VALUES (%s,1) RETURNING id",
            (START,),
        ).fetchone()[0]
        week = conn.execute(
            "INSERT INTO training_plan_weeks(plan_id,week_number) VALUES (%s,1) RETURNING id",
            (pid,),
        ).fetchone()[0]
        key = conn.execute(
            "INSERT INTO training_plan_workouts(week_id,day_of_week,sets,baseline_sets,reps) VALUES (%s,1,2,2,8) RETURNING id",
            (week,),
        ).fetchone()[0]
    assert (
        upgrade_database(dsn).compatible and not upgrade_database(dsn).pending_revisions
    )
    with psycopg.connect(dsn) as conn:
        with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
            conn.execute("UPDATE training_plan_workouts SET sets=5 WHERE id=%s", (key,))
            conn.execute(
                "UPDATE training_plan_workouts SET reps=NULL WHERE id=%s", (key,)
            )
        assert conn.execute(
            "SELECT sets,reps FROM training_plan_workouts WHERE id=%s", (key,)
        ).fetchone() == (2, 8)


def test_owned_generation_uses_reviewed_targets_per_profile(runtime, monkeypatch):
    from pete_e.application.composition import provide_plan_service
    from pete_e.domain import schedule_rules
    from pete_e.infrastructure.command_target_repository import CommandTargetRepository
    from pete_e.application.plan_read_model import PlanReadModel
    from pete_e.api_routes import web  # noqa: F401
    from pete_e.application.web_console import _aggregate_plan_preview_rows

    equipment.exports.configured(runtime, runtime.a)
    dal = PostgresDal(runtime.pool)
    with runtime.pool.connection() as conn:
        conn.execute("""INSERT INTO wger_exercise(id,uuid,name)
            SELECT i,gen_random_uuid(),'Synthetic '||i FROM generate_series(1,2000) i
            ON CONFLICT(id) DO NOTHING""")
        identities = dict(
            conn.execute("SELECT id,uuid::text FROM wger_exercise").fetchall()
        )
    dal.save_exercise_performance_metadata(
        ExercisePerformance(
            identities[801],
            "duration_hold",
            "seconds",
            "none",
            "bilateral",
            "not_applicable",
            "operator",
        )
    )
    dal.save_exercise_performance_metadata(
        ExercisePerformance(
            identities[802],
            "weighted_repetitions",
            "repetitions",
            "kg",
            "unilateral",
            "per_side",
            "operator",
        )
    )
    service = provide_plan_service(dal=dal)
    monkeypatch.setattr(
        service.factory,
        "_get_core_candidates",
        lambda *_: [dict(exercise_id=801, difficulty=1)],
    )
    monkeypatch.setattr(
        service.factory,
        "_get_assistance_candidates",
        lambda *_: [
            dict(exercise_id=802, difficulty=1),
            dict(exercise_id=803, difficulty=1),
        ],
    )
    monkeypatch.setattr(
        dal,
        "get_training_max_evidence_for_profile",
        lambda owner: [
            dict(
                profile_id=owner,
                ownership_source="profile",
                source_assessment_id=uuid4(),
                lift_code=code,
                tm_kg=100,
            )
            for code in schedule_rules.LIFT_CODE_BY_ID.values()
        ],
    )
    for owner, revision, seconds, kg in [
        (runtime.a, 1, 30, 10),
        (runtime.b, 0, 60, 14),
    ]:
        inventory = {
            identities[ex]: dict(kind="machine", minimum=1, maximum=150, increment=1)
            for ex in schedule_rules.LIFT_CODE_BY_ID
        }
        inventory[identities[801]] = dict(kind="none", generation_seconds=seconds)
        inventory[identities[802]] = dict(
            kind="dumbbell", weights=[kg, kg + 2], generation_kg=kg + 1
        )
        equipment.put(runtime, owner, revision, inventory)
        from pete_e.infrastructure.rest_repository import update_policy

        update_policy(
            runtime.pool,
            principal=equipment.exports.PRINCIPAL,
            profile_id=owner,
            expected_revision=0,
            groups={"core": seconds + 1, "assistance": 88},
            overrides={},
        )
        target = equipment.commands.target(runtime, profile=owner, operation="plan")
        with CommandTargetRepository(runtime.pool).execution(target.id):
            pid = service.create_and_persist_531_block(START)
            assert service.create_and_persist_531_block(START) == pid
            preview = _aggregate_plan_preview_rows(
                PlanReadModel(dal).plan_for_week(START, profile_id=owner)["rows"]
            )
            assert any(f"x {seconds} s" in row["exercise_name"] for row in preview)
            assert any(row.get("rest_seconds") == seconds + 1 for row in preview)
            for week in range(1, 5):
                rows = dal.get_plan_week_rows(pid, week)
                trace = dal.get_plan_decision_trace(pid, week)[-1]["payload"]["rest"]
                assert {r["seconds"] for r in trace if r["exercise_id"] == 801} == {
                    seconds + 1
                }
                assert {r["seconds"] for r in trace if r["exercise_id"] == 802} == {88}
                main = [
                    r["details"]["rest_policy"]
                    for r in rows
                    if r["exercise_id"] in schedule_rules.MAIN_LIFT_IDS
                ]
                assert sum(r["group"] == "warmup" for r in main) == (
                    0 if week == 4 else 12
                )
                if week == 2:
                    assert [r["seconds"] for r in main] == ([60] * 3 + [165] * 3) * 4
                assert {
                    r["details"]["duration_seconds"]
                    for r in rows
                    if r["exercise_id"] == 801
                } == {seconds}
                assert {
                    r["target_weight_kg"] for r in rows if r["exercise_id"] == 802
                } == {kg}

        update_policy(
            runtime.pool,
            principal=equipment.exports.PRINCIPAL,
            profile_id=owner,
            expected_revision=1,
            groups={"warmup": 0, "core": 120},
            overrides={},
        )
        with CommandTargetRepository(runtime.pool).execution(target.id):
            assert service.create_and_persist_531_block(START) == pid
            retained = dal.get_plan_week_rows(pid, 2)
            assert {
                r["details"]["rest_policy"]["seconds"]
                for r in retained
                if r["exercise_id"] == 801
            } == {seconds + 1}
