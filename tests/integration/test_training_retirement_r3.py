"""Rehearse R2 -> R3 only on scoped synthetic copies from the guarded factory."""

from datetime import date
import json

import psycopg
from psycopg_pool import ConnectionPool
import pytest

from pete_e.application.exceptions import ConflictError
from pete_e.infrastructure import release_reads, schema_migrations as schema
from pete_e.infrastructure.command_target_repository import CommandTargetRepository
from pete_e.infrastructure.postgres_dal import PostgresDal
from tests.integration import test_training_retirement_r0_postgres as audit
from tests.integration import test_workout_switch as switch

R2 = "20261227_coach_evidence"
R3 = "20261228_training_retirement"
pytestmark = [
    pytest.mark.integration,
    pytest.mark.parametrize("runtime", [R2], indirect=True),
]
runtime = audit.runtime
prepared = audit.prepared
daily = audit.daily

UNCHANGED = tuple(t for t in switch.RETAINED if t != "training_plans") + (
    "training_cycle",
    "strength_test_result",
    "training_max",
    "strength_slot_assignments",
    "coach_prescriptions",
    "coach_approvals",
    "jefit_cutover_decisions",
    "workout_source_fences",
    "workout_source_rollbacks",
    "plan_readiness_adjustments",
)
STATE = ("training_plans", "strength_programme_episodes", "strength_episode_stages")


def activated(s):
    audit.rehearsal.ops.grant(s)
    s.api.activate_daily(s.owner, s.run.a, s.source.id, s.grant, date(2024, 1, 1))
    return s.run


def episode(conn, owner, plan):
    eid = conn.execute(
        """INSERT INTO strength_programme_episodes(profile_id,template_key,template_version,start_date)
           VALUES (%s,'synthetic',1,'2026-09-01') RETURNING id""",
        (owner,),
    ).fetchone()[0]
    sid = conn.execute(
        """INSERT INTO strength_episode_stages
           (episode_id,ordinal,stage_kind,block_number,planned_start_date,duration_weeks,
            status,generated_training_plan_id,transition_reason)
           VALUES (%s,1,'531_block',1,'2026-09-14',4,'active',%s,'original') RETURNING id""",
        (eid, plan),
    ).fetchone()[0]
    conn.execute(
        """INSERT INTO strength_episode_stages
           (episode_id,ordinal,stage_kind,block_number,planned_start_date,duration_weeks,status)
           VALUES (%s,0,'assessment',NULL,'2026-09-07',1,'completed'),
                  (%s,2,'531_block',2,'2026-10-12',4,'pending')""",
        (eid, eid),
    )
    return eid, sid


def assert_previous_release(dsn, monkeypatch, *, compatible):
    # R2 used the same strict prefix validator. Pin the exact prior manifest and probes.
    previous = schema.load_manifest()[:56]
    assert previous[-1].revision == R2
    with monkeypatch.context() as old:
        old.setattr(schema, "load_manifest", lambda *_: previous)
        old.setattr(
            schema,
            "SCHEMA_PROBES",
            tuple(
                probe
                for probe in schema.SCHEMA_PROBES
                if probe.revision in {m.revision for m in previous}
            ),
        )
        status = schema.inspect_database(dsn)
        assert status.compatible is compatible
        if not compatible:
            assert status.state == "invalid" and "more revisions" in status.detail


def test_restore_upgrade_reconcile_and_retry(
    daily, disposable_database_factory, monkeypatch
):
    db = activated(daily)
    plan = audit.legacy_block(db, db.a, "Owned")
    sibling = audit.legacy_block(db, db.b, "Sibling")
    unowned = audit.legacy_block(db, None, "Global")
    prior = audit.historical_target(
        db, profile=db.a, initial_plan_id=plan, operation="daily"
    )
    blocked = audit.historical_target(db, profile=db.a, initial_plan_id=plan)
    with db.pool.connection() as conn:
        eid, sid = episode(conn, db.a, plan)
        episode(conn, db.b, sibling)
        conn.execute(
            """UPDATE training_plans SET metadata='{"plan_decision_trace":{"4":[{"stage":"old"}]}}'
                        WHERE id=%s""",
            (plan,),
        )
        conn.execute(
            "INSERT INTO training_cycle(start_date,current_week,current_block) VALUES ('2026-09-01',4,1)"
        )
        conn.execute(
            """INSERT INTO strength_test_result
                     (profile_id,plan_id,lift_code,test_date,test_reps,test_weight_kg,e1rm_kg,tm_kg)
                     VALUES (%s,%s,'SQUAT','2026-09-01',5,90,105,95)""",
            (db.a, plan),
        )
        conn.execute(
            """INSERT INTO training_max(profile_id,lift_code,tm_kg,measured_at,source)
                     VALUES (%s,'SQUAT',95,'2026-09-01','legacy')""",
            (db.a,),
        )
        conn.execute(
            """INSERT INTO coach_approvals(request_id,profile_id,zone,actor,recorded,document)
                        VALUES (gen_random_uuid(),%s,'Europe/London','synthetic',now(),'{}')""",
            (db.a,),
        )
        assert conn.execute(
            "SELECT exercise_name FROM sp_plan_for_day(%s,%s::bigint)",
            (audit.MONDAY, db.a),
        ).fetchall() == [("Owned",)]
        old_times = conn.execute(
            """SELECT e.updated_at,s.updated_at FROM strength_programme_episodes e
                                   JOIN strength_episode_stages s ON s.episode_id=e.id WHERE s.id=%s""",
            (sid,),
        ).fetchone()
    db.pool.close()
    backup = disposable_database_factory("r2backup", template_dsn=db.dsn)
    restored = disposable_database_factory("r2restore", template_dsn=backup)
    assert_previous_release(restored, monkeypatch, compatible=True)
    before = switch.snapshot(backup, UNCHANGED + STATE)
    assert switch.snapshot(restored, UNCHANGED + STATE) == before
    assert schema.load_manifest()[56].revision == R3
    assert schema.upgrade_database(restored).current_revision == "20270104_body_measurements"
    assert_previous_release(restored, monkeypatch, compatible=False)
    assert_previous_release(backup, monkeypatch, compatible=True)
    after = switch.snapshot(restored, UNCHANGED + STATE + ("training_retirements",))
    assert schema.upgrade_database(restored).compatible
    assert switch.snapshot(restored, tuple(after)) == after
    assert all(after[t] == before[t] for t in UNCHANGED)
    # Every sibling, legacy row and historical field must survive byte-for-byte
    # in the JSON projection apart from the five explicitly changed fields.
    (receipt,) = after["training_retirements"]
    timestamp = json.loads(receipt[0])["retired_at"]
    for table, key, changes in (
        ("training_plans", plan, {"is_active": False}),
        (
            "strength_programme_episodes",
            eid,
            {"status": "cancelled", "updated_at": timestamp},
        ),
        (
            "strength_episode_stages",
            sid,
            {"status": "cancelled", "updated_at": timestamp},
        ),
    ):

        def rows(snapshot):
            return {
                row["id"]: row for row in (json.loads(v) for (v,) in snapshot[table])
            }

        expected = rows(before)
        expected[key].update(changes)
        assert rows(after) == expected
    with ConnectionPool(restored, min_size=1, max_size=4) as pool:
        with pool.connection() as conn:
            assert conn.execute("""SELECT profile_id,grant_id,plan_id,was_active,episode_id,episode_status,
                                stage_id,stage_status,episode_updated_at,stage_updated_at
                                FROM training_retirements""").fetchall() == [
                (
                    db.a,
                    daily.grant,
                    plan,
                    True,
                    eid,
                    "active",
                    sid,
                    "active",
                    *old_times,
                )
            ]
            assert conn.execute(
                "SELECT id FROM training_plans WHERE is_active ORDER BY id"
            ).fetchall() == [(sibling,), (unowned,)]
            assert conn.execute("""SELECT profile_id,status FROM strength_programme_episodes
                                   ORDER BY id""").fetchall() == [
                (db.a, "cancelled"),
                (db.b, "active"),
            ]
            assert conn.execute(
                """SELECT status,generated_training_plan_id,transition_reason
                                FROM strength_episode_stages WHERE episode_id=%s ORDER BY ordinal""",
                (eid,),
            ).fetchall() == [
                ("completed", None, None),
                ("cancelled", plan, "original"),
                ("pending", None, None),
            ]
            for name, count in (("day", 1), ("week", 3)):
                query = f"SELECT exercise_name FROM sp_plan_for_{name}(%s,%s::bigint)"
                assert conn.execute(query, (audit.MONDAY, db.a)).fetchall() == []
                assert (
                    conn.execute(query, (audit.MONDAY, db.b)).fetchall()
                    == [("Sibling",)] * count
                )
                assert (
                    conn.execute(
                        f"SELECT exercise_name FROM sp_plan_for_{name}(%s)",
                        (audit.MONDAY,),
                    ).fetchall()
                    == [("Global",)] * count
                )
            with pytest.raises(
                psycopg.errors.RaiseException, match="immutable"
            ), conn.transaction():
                conn.execute("DELETE FROM training_retirements")
        counts = release_reads.summary(pool)["dependencies"]
        assert counts["retired_plans"] == counts["retired_episodes"] == 1
        assert counts["retained"] == 0 and counts["global_cycles"] == 1
        assert counts["relying"] == counts["unowned"] == counts["episodes"] == 1
        from pete_e.infrastructure.strength_programme_repository import (
            PostgresStrengthProgrammeRepository,
        )

        history = PostgresStrengthProgrammeRepository(pool)
        assert history.get_active_for_profile(db.a) is None
        assert history.get_for_profile(db.b, eid) is None
        archived = history.get_for_profile(db.a, eid)
        assert archived.episode.status.value == "cancelled"
        assert archived.stage(1).generated_training_plan_id == plan
        dal = PostgresDal(pool)
        assert dal.get_plan_decision_trace_for_profile(db.a, plan, 4) == [
            {"stage": "old"}
        ]
        assert dal.get_plan_decision_trace_for_profile(db.b, plan, 4) is None
        repo = CommandTargetRepository(pool)
        assert repo.authorize_execution(prior.id) == prior
        with pytest.raises(ConflictError, match="retired"):
            repo.authorize_execution(blocked.id)


@pytest.mark.parametrize(
    "case",
    [
        "fence_only",
        "rollback",
        "stopped",
        "zone_mismatch",
        "inactive",
        "foreign_plan",
        "unowned_plan",
        "foreign_episode",
        "queued",
        "pending_delivery",
    ],
)
def test_uncertain_profiles_stay_unchanged(daily, case):
    db = daily.run
    if case == "fence_only":
        switch.stage(db)
    else:
        activated(daily)
    plan = audit.legacy_block(db, db.a, "Owned")
    other = audit.legacy_block(db, None if case == "unowned_plan" else db.b, "Other")
    if case == "rollback":
        switch.stage(db, rollback=True)
    if case == "stopped":
        daily.api.stop(daily.owner, db.a, daily.source.id)
    if case == "pending_delivery":
        recipient = audit.recipient(db, daily.owner, db.a)["id"]
        message = audit.target(db, profile=db.a, operation="message_resend")
    if case == "queued":
        command = audit.historical_target(db, profile=db.a, initial_plan_id=plan)
    with db.pool.connection() as conn:
        if case == "zone_mismatch":
            conn.execute("UPDATE user_profiles SET timezone='UTC' WHERE id=%s", (db.a,))
        if case == "inactive":
            conn.execute(
                "UPDATE user_profiles SET is_active=false,is_default=false WHERE id=%s",
                (db.a,),
            )
        if case == "queued":
            conn.execute(
                """INSERT INTO application_jobs
                         (id,operation,status,request_id,correlation_id,command_target_id)
                         VALUES ('retained','plan','queued','synthetic','synthetic',%s)""",
                (command.id,),
            )
        if case == "pending_delivery":
            conn.execute(
                """INSERT INTO profile_command_deliveries
                         (target_id,profile_id,recipient_id,message_key,body) VALUES (%s,%s,%s,'old','synthetic')""",
                (message.id, db.a, recipient),
            )
        episode(
            conn,
            db.b if case == "foreign_episode" else db.a,
            other if case in {"foreign_plan", "unowned_plan"} else plan,
        )
    before = switch.snapshot(db.dsn, UNCHANGED + STATE)
    assert schema.upgrade_database(db.dsn).compatible
    assert switch.snapshot(db.dsn, tuple(before)) == before
    assert switch.snapshot(db.dsn, ("training_retirements",)) == {
        "training_retirements": []
    }


def test_interrupted_conversion_rolls_back_then_recovers(
    daily, disposable_database_factory
):
    db = activated(daily)
    plan = audit.legacy_block(db, db.a, "Owned")
    with db.pool.connection() as conn:
        episode(conn, db.a, plan)
    db.pool.close()
    restored = disposable_database_factory("repair", template_dsn=db.dsn)
    with psycopg.connect(restored) as conn:
        # Simulate an unexpected local trigger suppressing the last update.
        conn.execute("""CREATE FUNCTION suppress_test_update() RETURNS trigger LANGUAGE plpgsql AS $$
                        BEGIN RETURN NULL; END $$;
                        CREATE TRIGGER suppress_test_update BEFORE UPDATE ON training_plans
                        FOR EACH ROW EXECUTE FUNCTION suppress_test_update()""")
    before = switch.snapshot(restored, UNCHANGED + STATE + ("petee_schema_migrations",))
    with pytest.raises(
        schema.SchemaMigrationError, match="Incomplete training retirement"
    ):
        schema.upgrade_database(restored)
    assert switch.snapshot(restored, tuple(before)) == before
    assert schema.inspect_database(restored).current_revision == R2
    with psycopg.connect(restored) as conn:
        assert conn.execute(
            "SELECT to_regclass('training_retirements')"
        ).fetchone() == (None,)
        conn.execute("DROP TRIGGER suppress_test_update ON training_plans")
    assert schema.upgrade_database(restored).compatible
    with psycopg.connect(restored) as conn:
        assert conn.execute("SELECT plan_id FROM training_retirements").fetchall() == [
            (plan,)
        ]
        assert not conn.execute("SELECT FROM training_plans WHERE is_active").fetchall()


@pytest.mark.parametrize("state", ["plan", "episode", "empty"])
def test_independent_lifecycle_records_and_retention_probe(daily, state):
    db = activated(daily)
    plan = audit.legacy_block(db, db.a, "Standalone") if state == "plan" else None
    eid = None
    if state == "episode":
        with db.pool.connection() as conn:
            eid = conn.execute(
                """INSERT INTO strength_programme_episodes
                                (profile_id,template_key,template_version,start_date)
                                VALUES (%s,'synthetic',1,'2026-09-01') RETURNING id""",
                (db.a,),
            ).fetchone()[0]
    assert schema.upgrade_database(db.dsn).compatible
    with db.pool.connection() as conn:
        assert not conn.execute("SELECT FROM training_plans WHERE is_active").fetchall()
        assert not conn.execute(
            "SELECT FROM strength_programme_episodes WHERE status='active'"
        ).fetchall()
        rows = conn.execute("""SELECT plan_id,was_active,episode_id,episode_status,stage_id
                            FROM training_retirements""").fetchall()
        if state == "empty":
            assert rows == []
            conn.execute(
                "ALTER TABLE training_retirements DISABLE TRIGGER keep_training_retirement"
            )
        else:
            assert rows == [
                (plan, True if plan else None, eid, "active" if eid else None, None)
            ]
    if state == "empty":
        status = schema.inspect_database(db.dsn)
        assert not status.compatible and status.state == "incomplete"
