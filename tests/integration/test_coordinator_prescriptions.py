"""Real scoped reads and persistence. TM receipts and the provider are synthetic."""

from datetime import date, timedelta
from uuid import uuid4

import pytest

from pete_e.application.composition import provide_plan_service
from pete_e.domain.provider_connection import ConnectionUnavailable
from pete_e.application.plan_read_model import PlanReadModel
from pete_e.application.services import WgerExportService
from pete_e.api_routes import web  # noqa: F401  # Initialize route dependencies.
from pete_e.application.web_console import _aggregate_plan_preview_rows
from pete_e.domain import schedule_rules
from pete_e.domain.weekly_plan_presentation import render_treadmill_instruction
from pete_e.infrastructure.command_target_repository import CommandTargetRepository
from pete_e.infrastructure.postgres_dal import PostgresDal
from pete_e.infrastructure.equipment_repository import update_inventory
from tests.integration import test_wger_evidence_integration as support
from tests.integration.test_profile_commands_integration import target
from tests.wger_export_support import WgerServer

runtime = support.runtime
pytestmark = pytest.mark.integration
START = date(2026, 9, 14)


@pytest.mark.parametrize("stale", [False, True])
def test_owned_generation_through_preview_and_export(runtime, monkeypatch, stale):
    dal = PostgresDal(runtime.pool)
    source = support.source(runtime, runtime.a)
    commands = [
        target(runtime, profile=p, operation="plan") for p in (runtime.a, runtime.b)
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
    service = provide_plan_service(dal=dal)
    from unittest.mock import Mock

    difficulty = Mock(wraps=dal.get_exercise_difficulty_cap)
    monkeypatch.setattr(dal, "get_exercise_difficulty_cap", difficulty)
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
        with CommandTargetRepository(runtime.pool).execution(command.id):
            plan = service.create_and_persist_531_block(START)
            assert service.create_and_persist_531_block(START) == plan
        difficulty.assert_called_with(as_of_date=command.local_date, profile_id=owner)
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
        changes = trace[-1]["payload"]["prescription_changes"]
        assert len(changes) == (5 if owner == runtime.a else 0)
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
        server = WgerServer()
        for exercise_id, identity in support.query(
            runtime, "SELECT id,uuid FROM wger_exercise"
        ):
            server.objects["exercise", exercise_id] = {
                "id": exercise_id,
                "uuid": str(identity),
            }

        def factory(**kwargs):
            client = runtime.service.client("wger", **kwargs)
            client._request_once = server.send
            return client

        export = WgerExportService(dal, client_factory=factory)
        payload = export._build_payload_from_rows(plan, 1, rows, plan_start_date=START)
        export._annotate_week_payload(payload, 1)
        entries = [e for d in payload["days"] for e in d["exercises"]]
        if owner == runtime.b:
            assert all("Steady run" not in str(e["comment"]) for e in entries)
            with pytest.raises(ConnectionUnavailable):
                export.replace_stored_plan_week(
                    plan_id=plan, week_number=1, start_date=START
                )
            assert not server.writes()
            continue
        export.replace_stored_plan_week(plan_id=plan, week_number=1, start_date=START)
        writes = server.writes()
        export.replace_stored_plan_week(plan_id=plan, week_number=1, start_date=START)
        assert server.writes() == writes
        slots = [v for (kind, _), v in server.objects.items() if kind == "slot-entry"]
        assert any(
            e["exercise"] == 530 and "steady" in e.get("comment", "").lower()
            for e in slots
        )
        run = next(r for r in rows if r["comment"] == "Steady run")
        assert run["details"] == schedule_rules.steady_run_details()
        assert [
            r["exercise_name"] for r in preview if r.get("details") == run["details"]
        ] == ["Steady run"]
        day_rows = PlanReadModel(dal).plan_for_day(
            START + timedelta(days=3), profile_id=owner
        )["rows"]
        assert [r["details"] for r in day_rows if r["exercise_id"] == 530] == [
            run["details"]
        ]
        assert "steady" in render_treadmill_instruction(run["details"]).lower()
        wire = next(e for e in entries if e["details"] == run["details"])
        assert "steady" in export._entry_comment_for_api(wire).lower()
        assert "interval" not in str(wire).lower()
        reduced = [
            r
            for r in rows
            if r["day_of_week"] == 2 and r["sets"] == 2 and r["reps"] in (8, 10)
        ]
        assert len(reduced) == 2
        for row in reduced:
            assert row["baseline_sets"] == 2
            assert any(
                r["exercise_name"] == row["exercise_name"] and r["sets"] == 2
                for r in preview
            )
            entry = next(
                e
                for e in payload["days"][1]["exercises"]
                if e["exercise"] == row["exercise_id"]
            )
            slot_ids = {e["id"] for e in slots if e["exercise"] == entry["exercise"]}
            assert any(
                kind == "sets-config"
                and v["slot_entry"] in slot_ids
                and v["value"] == 2
                for (kind, _), v in server.objects.items()
            )
    assert reads == [runtime.a, runtime.b]
