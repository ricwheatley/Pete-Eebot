"""Exercise real journal, plan, source lease and evidence with synthetic v2 responses."""

from uuid import uuid4

import psycopg
import pytest

from pete_e.domain.exercise_performance import ExercisePerformance
from pete_e.infrastructure.postgres_dal import PostgresDal
from pete_e.infrastructure.schema_migrations import upgrade_database
from tests.integration import test_equipment_integration as equipment

runtime = equipment.runtime
START = equipment.START
pytestmark = pytest.mark.integration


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
