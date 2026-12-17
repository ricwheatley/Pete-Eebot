"""Real scoped reads and persistence. TM receipts and the provider are synthetic."""

from datetime import date, timedelta
from uuid import uuid4

import pytest

from tests.routine_samples import seed_routines
from pete_e.application.composition import provide_plan_generation_context_assembler
from pete_e.domain.coordinator_evidence import project
from pete_e.domain.unified_load_coordinator import UnifiedLoadCoordinator
from pete_e.application.plan_read_model import PlanReadModel
from pete_e.api_routes import web  # noqa: F401  # Initialize route dependencies.
from pete_e.application.web_console import _aggregate_plan_preview_rows
from pete_e.domain import schedule_rules
from pete_e.domain.command_target import target_scope
from pete_e.infrastructure.postgres_dal import PostgresDal
from pete_e.infrastructure.equipment_repository import update_inventory
from tests.integration import test_wger_evidence_integration as support
from tests.integration.test_profile_commands_integration import historical_target

runtime = support.runtime
pytestmark = pytest.mark.integration
START = date(2026, 9, 14)


@pytest.mark.parametrize("stale", [False, True])
def test_scoped_routine_evidence_through_persistence_and_preview(runtime, monkeypatch, stale):
    dal = PostgresDal(runtime.pool)
    source = support.source(runtime, runtime.a)
    commands = [
        historical_target(runtime, profile=p) for p in (runtime.a, runtime.b)
    ]
    end = commands[0].local_date - timedelta(days=1)
    support.reconcile(
        runtime, source, [support.row(day=end)], start=end - timedelta(days=13), end=end
    )
    with runtime.pool.connection() as conn:
        conn.execute("""INSERT INTO wger_exercise(id,uuid,name)
            SELECT i,gen_random_uuid(),'Exercise '||i FROM generate_series(1,2000) i
            ON CONFLICT(id) DO NOTHING""")
        device = conn.execute(
            """INSERT INTO "Device"(name) VALUES ('runner') RETURNING device_id"""
        ).fetchone()[0]
        kind = conn.execute(
            """INSERT INTO "WorkoutType"(name) VALUES ('Test Run') RETURNING type_id"""
        ).fetchone()[0]
        for owner, km, offsets in (
            (runtime.a, 15, range(0, 28, 3)),
            (runtime.b, 2, [9] if stale else [0]),
            (None, 50, [0]),
            (runtime.a, 50, [-1]),
        ):
            for offset in offsets:
                day = end - timedelta(days=offset)
                conn.execute(
                    """INSERT INTO "Workout"(workout_id,profile_id,type_id,device_id,
                    start_time,end_time,duration_sec,total_distance_km)
                    VALUES (%s,%s,%s,%s,%s,%s + interval '1 hour',3600,%s)""",
                    (uuid4(), owner, kind, device, day, day, km),
                )

    if stale:
        from datetime import datetime, timezone
        from pete_e.domain import strength_facts

        class Later(datetime):
            @classmethod
            def now(cls, tz=timezone.utc):
                return datetime.now(tz) + timedelta(days=8)

        monkeypatch.setattr(strength_facts, "datetime", Later)

    # Two loaded owners cannot both have an executable Wger slot. Substitute
    # only the independent verified TM read, never the loaded-plan gate.
    reads = []

    def maxima(owner):
        reads.append(owner)
        return [
            dict(
                profile_id=owner,
                ownership_source="profile",
                source_assessment_id=uuid4(),
                lift_code=lift,
                tm_kg=100 if owner == runtime.a else 150,
            )
            for lift in schedule_rules.LIFT_CODE_BY_ID.values()
        ]

    monkeypatch.setattr(dal, "get_training_max_evidence_for_profile", maxima)
    for command in commands:
        owner = command.profile_id
        inventory = {
            str(identity): dict(
                kind="bar",
                empty=20,
                symmetric=True,
                plates=[dict(kg=1.25, quantity=120)],
            )
            for ex, identity in support.query(
                runtime, "SELECT id,uuid FROM wger_exercise"
            )
            if ex in schedule_rules.LIFT_CODE_BY_ID
        }
        update_inventory(
            runtime.pool,
            principal=support.connections.PRINCIPAL,
            profile_id=owner,
            expected_revision=0,
            inventory=inventory,
        )
        with target_scope(command):
            snapshot = provide_plan_generation_context_assembler(dal=dal).assemble(
                generation_date=START
            )
            assert snapshot.athlete_ref.profile_id == owner
            coordinator = UnifiedLoadCoordinator()
            coordinator.assemble_context(
                plan_start_date=START, week_number=1, evidence=project(snapshot)
            )
            plan = seed_routines(
                dal, owner, START, trace=coordinator.decision_trace[0].to_dict(),
                bench=85 if owner == runtime.a else 127.5,
            )
            assert dal.get_active_plan_for_profile(owner)["id"] == plan
        rows = dal.get_plan_week_rows(plan, 1)
        assert {r["plan_profile_id"] for r in rows} == {owner}
        trace = dal.get_plan_decision_trace(plan, 1)
        evidence = trace[0]["payload"]
        assert evidence["observation_cutoff"] == end.isoformat()
        assert all(
            dal.get_plan_decision_trace(plan, n)[0]["payload"]["snapshot_id"]
            == evidence["snapshot_id"]
            for n in range(2, 5)
        )
        assert any(
            r["exercise_id"] == 73
            and r["target_weight_kg"] == (85 if owner == runtime.a else 127.5)
            for r in rows
        )
        assert evidence["readiness_fallback"] and evidence["readiness_score"] is None
        if owner == runtime.b:
            assert evidence["running_status"] == ("stale" if stale else "available")
            assert evidence["run_minutes"] == (None if stale else 60)
        else:
            assert evidence["strength_status"] == ("stale" if stale else "available")
            assert evidence["run_minutes"] == 300
        assert evidence["external_volume_kg"] == (
            500 if owner == runtime.a and not stale else None
        )
        assert evidence["historical_weekly_load"] == (
            152.5 if owner == runtime.a and not stale else None
        )
        preview = _aggregate_plan_preview_rows(
            PlanReadModel(dal).plan_for_week(START, profile_id=owner)["rows"]
        )
        assert preview
    assert reads == [runtime.a, runtime.b]
