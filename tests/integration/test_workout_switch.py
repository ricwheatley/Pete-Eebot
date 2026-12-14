"""Only the guarded disposable database factory can stage these rehearsals."""

from datetime import datetime, timezone
from hashlib import sha256
from shutil import copytree
from types import SimpleNamespace

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
import pytest

from pete_e.application.api_services import MetricsService
from pete_e.application.exceptions import ConflictError
from pete_e.application.jobs import ApplicationJobService
from pete_e.application.profile_commands import run_target, local_principal
from pete_e.application.profile_service import ProfileService
from pete_e.cli.profile_jobs import scheduled_targets
from pete_e.domain.provider_connection import ConnectionUnavailable
from pete_e.infrastructure import di_container, workout_switch
from pete_e.infrastructure.connection_credentials import ConnectionCredentials
from pete_e.infrastructure.connection_repository import PostgresConnectionRepository
from pete_e.infrastructure.command_target_repository import (
    CommandTargetRepository,
    retained_wger_import,
)
from pete_e.infrastructure.job_repository import PostgresApplicationJobRepository
from pete_e.infrastructure.postgres_dal import PostgresDal
from pete_e.infrastructure.profile_repository import PostgresProfileRepository
from pete_e.infrastructure.schema_migrations import inspect_database, upgrade_database
from tests.integration import test_strength_completion_integration as completion
from tests.integration import test_jefit_evidence as evidence
from tests.integration import test_provider_connections_integration as connections
from tests.integration import test_wger_exports_integration as exports
from tests import test_daily_sync_service as health
from tests.integration import test_jefit_import as observations
from tests.integration import test_wger_evidence_integration as history
from tests.integration.test_profile_commands_integration import recipient, target, user

runtime = history.runtime
pytestmark = pytest.mark.integration


RETAINED = (
    "user_profiles",
    "auth_user_profiles",
    "profile_delivery_recipients",
    "provider_connections",
    "training_plans",
    "training_plan_weeks",
    "training_plan_workouts",
    "strength_completion_reports",
    "strength_completion_current",
    "strength_difficulty_grants",
    "strength_difficulty_current",
    "wger_export_sources",
    "wger_export_intents",
    "wger_export_operations",
    "wger_export_objects",
    "wger_export_weeks",
    "wger_evidence_sources",
    "wger_evidence_imports",
    "wger_evidence_rows",
    "wger_evidence_days",
    "wger_evidence_current",
    "profile_command_targets",
    "profile_command_deliveries",
    "application_jobs",
    "jefit_imports",
    "jefit_sessions",
    "jefit_logs",
    "jefit_sets",
)
LEDGER = "SELECT revision,checksum FROM petee_schema_migrations ORDER BY position"


def snapshot(dsn, tables=RETAINED):
    with psycopg.connect(dsn) as conn:
        return {
            name: conn.execute(
                sql.SQL("SELECT to_jsonb(t)::text FROM {} t ORDER BY 1").format(
                    sql.Identifier(name)
                )
            ).fetchall()
            for name in tables
        }


def credential_inventory(dsn, credentials):
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        bindings = [
            PostgresConnectionRepository._from_row(row)
            for row in conn.execute("SELECT * FROM provider_connections")
        ]
    root = credentials.root
    assert root.stat().st_mode & 0o077 == 0
    assert set(root.iterdir()) == {root / f"{b.id}.json" for b in bindings}
    for binding in bindings:
        assert credentials.read(binding)
    return {p.name: sha256(p.read_bytes()).digest() for p in root.iterdir()}


def populate(runtime):
    _, receipt, _, _ = evidence.populate_legacy(runtime)
    source = runtime.repository.select("wger", profile_id=runtime.a)
    strength = completion.setup(runtime, binding=source)
    assert strength.repo.difficulty(runtime.a, as_of_date=completion.CUTOFF)["grant_id"]
    actor = user(runtime, runtime.a)
    destination = recipient(runtime, actor, runtime.a)
    preview = target(runtime, profile=runtime.a, principal=actor, operation="daily")
    plan = target(runtime, profile=runtime.a, principal=actor, operation="plan")
    with CommandTargetRepository(runtime.pool).execution(plan.id):
        PostgresDal(runtime.pool).save_full_plan_for_profile(
            runtime.a,
            {
                "start_date": history.START,
                "weeks": 1,
                "plan_weeks": [{"week_number": 1, "workouts": []}],
            },
        )
    sync = target(runtime, profile=runtime.a, operation="sync")
    with runtime.pool.connection() as conn:
        # Historical synthetic receipt only. Never invoke a sender.
        conn.execute(
            """INSERT INTO profile_command_deliveries(target_id,profile_id,recipient_id,message_key,body,status)
               VALUES (%s,%s,%s,'summary','Synthetic','sent')""",
            (preview.id, runtime.a, destination["id"]),
        )
        assert conn.execute(
            "SELECT id FROM training_plans WHERE command_target_id=%s", (plan.id,)
        ).fetchone()
        conn.execute(
            "INSERT INTO application_jobs(id,operation,status,request_id,correlation_id,command_target_id) VALUES ('old','sync','failed','r','c',%s)",
            (sync.id,),
        )
    api = observations.identity.service(runtime)
    api.bind_jefit(
        principal=observations.identity.ADMIN,
        profile_id=runtime.a,
        timezone_name="Europe/London",
        account_id="701",
        pat="first",
    )
    other = observations.identity.bind(api, runtime.b, "702", "second")
    row = dict(observations.session(), user_id=702)
    sibling_import = evidence.request_for(runtime, other)
    assert not evidence.save(runtime, other, sibling_import, [row]).completed
    sibling = target(runtime, profile=runtime.b, operation="plan")
    original = observe(runtime, 6)
    edited = observe(runtime, 9)
    assert original.revision != edited.revision
    return plan, sibling, receipt


def observe(runtime, reps):
    row = observations.session()
    row["logs"][0]["log_sets"][1]["reps"] = reps
    run = observations.command(runtime, observations.Harness(observations.page(row)))
    result = run(profile_id=runtime.a)
    assert not result.completed
    return result


@pytest.mark.parametrize("runtime", ["20261215_j03_evidence"], indirect=True)
def test_populated_backup_restore_and_upgrade(
    runtime, disposable_database_factory, tmp_path, monkeypatch
):
    # Only the revision 44 seed lacks the two fence tables.
    with monkeypatch.context() as legacy:
        legacy.setattr(workout_switch, "load_switch", lambda cur, profile_id: None)
        plan, sibling, receipt = populate(runtime)
    runtime.pool.close()
    before = snapshot(runtime.dsn)
    assert all(before.values())
    files = credential_inventory(runtime.dsn, runtime.credentials)
    with psycopg.connect(runtime.dsn) as conn:
        ledger = conn.execute(LEDGER).fetchall()
    backup = disposable_database_factory("backup", template_dsn=runtime.dsn)
    protected = ConnectionCredentials(
        copytree(runtime.credentials.root, tmp_path / "backup")
    )
    restored = disposable_database_factory("restore", template_dsn=backup)
    credentials = ConnectionCredentials(copytree(protected.root, tmp_path / "restore"))
    assert snapshot(restored) == before
    assert credential_inventory(restored, credentials) == files
    with psycopg.connect(restored) as conn:
        assert conn.execute(LEDGER).fetchall() == ledger
    upgrade_database(restored)
    assert upgrade_database(restored).pending_revisions == ()
    assert inspect_database(restored).compatible
    assert snapshot(restored) == before
    with psycopg.connect(restored) as conn:
        upgraded = conn.execute(LEDGER).fetchall()
        assert upgraded[:-6] == ledger
        assert [row[0] for row in upgraded[-6:]] == [
            "20261216_j06_fence",
            "20261217_j06t_trial",
            "20261218_j06a_readiness",
            "20261219_j06b_limits",
            "20261220_j06d_daily",
            "20261221_repeat_summary",
        ]
        assert not conn.execute("SELECT FROM workout_source_fences").fetchall()

    with ConnectionPool(restored, min_size=1, max_size=8) as pool:
        clone = SimpleNamespace(
            pool=pool,
            dsn=restored,
            a=runtime.a,
            b=runtime.b,
            repository=PostgresConnectionRepository(pool),
            credentials=credentials,
        )
        rehearse(clone, plan, sibling, receipt, before, monkeypatch)
        assert history.query(clone, LEDGER) == upgraded
        assert credential_inventory(restored, credentials) == files

    for database, store in [(runtime.dsn, runtime.credentials), (backup, protected)]:
        assert snapshot(database) == before
        assert credential_inventory(database, store) == files
        with psycopg.connect(database) as conn:
            assert conn.execute(LEDGER).fetchall() == ledger


def rehearse(runtime, plan, sibling, receipt, before, monkeypatch):
    repo = CommandTargetRepository(runtime.pool)
    sibling_targets = (
        "SELECT * FROM profile_command_targets WHERE profile_id=%s ORDER BY id"
    )
    sibling_pointer = "SELECT * FROM jefit_current_observations WHERE profile_id=%s"
    targets = history.query(runtime, sibling_targets, (runtime.b,))
    pointer = history.query(runtime, sibling_pointer, (runtime.b,))
    assert len(targets) == 2 and len(pointer) == 1
    prior = target(runtime, profile=runtime.a, operation="sync")
    stage(runtime)
    with pytest.raises(ConflictError):
        repo.authorize_execution(prior.id)
    assert repo.authorize_execution(sibling.id) == sibling
    during = target(runtime, profile=runtime.a, operation="sync")
    later = observe(runtime, 12)
    assert history.query(
        runtime,
        "SELECT DISTINCT facts->'reps' FROM jefit_sets WHERE profile_id=%s AND set_id='52' ORDER BY 1",
        (runtime.a,),
    ) == [(6,), (9,), (12,)]
    retained = snapshot(runtime.dsn)
    for name, rows in before.items():
        if name.startswith("jefit_") or name == "profile_command_targets":
            assert set(rows) <= set(retained[name])
        else:
            assert rows == retained[name]
    with repo.execution(during.id):
        with pytest.raises(RuntimeError, match="Busy rehearsal barrier"):
            stage(runtime, rollback=True)
    stage(runtime, rollback=True)
    assert snapshot(runtime.dsn) == retained
    for saved in (plan, prior, during, repo.get(later.revision)):
        assert repo.get(saved.id) == saved
        with pytest.raises(ConflictError):
            with repo.execution(saved.id):
                pytest.fail("Replayed command")
    with pytest.raises(ConflictError):
        observe(runtime, 15)
    with repo.execution(sibling.id):
        assert PostgresDal(runtime.pool).get_workout_switch(runtime.b) is None
    run_cycle(runtime, monkeypatch, phase="rollback")
    after = snapshot(runtime.dsn)
    for name, rows in retained.items():
        if name in ("profile_command_targets", "application_jobs"):
            assert set(rows) < set(after[name])
        else:
            assert rows == after[name]
    source = runtime.repository.select("wger", profile_id=runtime.a)
    assert (
        retained_wger_import(
            runtime.pool, source, receipt.summary.import_id, history.START, history.END
        )
        == receipt
    )
    assert history.query(runtime, sibling_targets, (runtime.b,)) == targets
    assert history.query(runtime, sibling_pointer, (runtime.b,)) == pointer


def stage(runtime, *, rollback=False):
    with runtime.pool.connection() as conn:
        # Exclude commands, operation lock acquisition and new registrations.
        for statement, params in (
            ("SELECT pg_try_advisory_xact_lock(1600160016)", ()),
            ("SELECT pg_try_advisory_xact_lock(160016,%s)", (runtime.a,)),
            ("SELECT pg_try_advisory_xact_lock(1600160017)", ()),
            ("SELECT pg_try_advisory_xact_lock(1300130013)", ()),
        ):
            if not conn.execute(statement, params).fetchone()[0]:
                raise RuntimeError("Busy rehearsal barrier")
        # Contend with independent leases until the phase change commits.
        conn.execute(
            """SELECT id FROM provider_connections WHERE profile_id=%s
               ORDER BY id FOR NO KEY UPDATE NOWAIT""",
            (runtime.a,),
        ).fetchall()
        for table, condition in (
            ("application_operation_locks", "true"),
            ("application_jobs", "status IN ('queued','running')"),
            ("profile_command_deliveries", "status='pending'"),
            ("wger_export_intents", "phase NOT IN ('complete','aborted')"),
            ("wger_export_operations", "state='pending'"),
        ):
            if conn.execute(
                f"SELECT 1 FROM {table} WHERE {condition} LIMIT 1"
            ).fetchone():
                raise RuntimeError(f"Undrained work in {table}")
        if rollback:
            conn.execute(
                "INSERT INTO workout_source_rollbacks VALUES (%s)", (runtime.a,)
            )
        else:
            conn.execute(
                "INSERT INTO workout_source_fences VALUES (%s,'2026-09-09 23:00Z','Europe/London')",
                (runtime.a,),
            )


def test_history_retention_and_no_replay(runtime):
    binding = history.source(runtime, runtime.a)
    history.reconcile(
        runtime, binding, [history.row(), history.row(2, day=history.END, session=2)]
    )
    (runtime.credentials.root / f"{binding.id}.json").unlink()
    observations.identity.service(runtime).bind_jefit(
        principal=observations.identity.ADMIN,
        profile_id=runtime.a,
        timezone_name="Europe/London",
        account_id="701",
        pat="first",
    )
    repo = CommandTargetRepository(runtime.pool)
    prior = target(runtime, profile=runtime.a, operation="sync")
    sibling = target(runtime, profile=runtime.b, operation="plan")
    with repo.execution(prior.id):
        with pytest.raises(RuntimeError, match="Busy rehearsal barrier"):
            stage(runtime)
    stage(runtime)
    assert repo.authorize_execution(sibling.id) == sibling
    with pytest.raises(ConflictError):
        repo.authorize_execution(prior.id)
    with pytest.raises(ConflictError):
        target(runtime, profile=runtime.a, operation="sync", identity=prior.id)
    metrics = MetricsService(
        PostgresDal(runtime.pool),
        profile_service=ProfileService(PostgresProfileRepository(runtime.pool)),
    )

    def report():
        return metrics.recent_workouts(
            7, history.END.isoformat(), principal=local_principal(), profile_slug="a"
        )

    before = report()
    assert (
        len(before["strength"]) == 1
        and before["strength"][0]["workout_date"] == history.START.isoformat()
    )
    assert before["strength_evidence"]["load_status"] == "unavailable"
    assert before["completed_history"]["status"] == "unavailable"
    with pytest.raises(ConnectionUnavailable):
        history.reconcile(runtime, binding, [history.row(3)])
    assert len(history.read(runtime, binding).rows) == 2
    run = observations.command(
        runtime, observations.Harness(observations.page(observations.session()))
    )
    receipt = run(profile_id=runtime.a)
    assert not receipt.completed and report() == before
    during = target(runtime, profile=runtime.a, operation="sync")
    stage(runtime, rollback=True)
    for saved in (prior, during):
        with pytest.raises(ConflictError):
            with repo.execution(saved.id):
                pytest.fail("Replayed command")
    with pytest.raises(ConflictError):
        run(profile_id=runtime.a)
    with pytest.raises(ConnectionUnavailable):
        with runtime.repository.lease(binding):
            pytest.fail("Resumed Wger")
    assert history.query(runtime, "SELECT target_id FROM jefit_sessions") == [
        (receipt.revision,)
    ]
    assert report() == before
    assert repo.get(prior.id) == prior
    assert (
        target(runtime, profile=runtime.a, operation="sync")
        .actor["workout_phase"]
        .startswith("rollback:")
    )


def test_scheduled_cycle(runtime, monkeypatch):
    stage(runtime)
    run_cycle(runtime, monkeypatch)


def run_cycle(runtime, monkeypatch, *, phase="offline"):
    from pete_e.application import sync
    from tenacity import wait_none

    monkeypatch.setattr(sync, "wait_exponential", lambda *args, **kwargs: wait_none())
    monkeypatch.setattr(sync, "wait_random", lambda *args, **kwargs: wait_none())
    repo = CommandTargetRepository(runtime.pool)
    for operation in (
        "plan",
        "generate_plan",
        "lets_begin",
        "repair-plan-targets",
        "wger-sync",
        "wger_week_replace",
        "message_resend",
        "morning_report_send",
    ):
        with pytest.raises(ConflictError):
            target(runtime, profile=runtime.a, operation=operation)
    dal = PostgresDal(runtime.pool)
    tables = (
        "training_plans",
        "profile_command_deliveries",
        "wger_export_operations",
        "wger_evidence_imports",
        "jefit_imports",
    )
    baseline = snapshot(runtime.dsn, tables)
    apple = health._Apple()

    def forbidden(*args, **kwargs):
        pytest.fail("Wger or outbound call")

    monkeypatch.setattr(di_container, "provide_postgres_dal", lambda: dal)
    monkeypatch.setattr(di_container, "provide_wger_client", forbidden)
    monkeypatch.setattr("pete_e.application.composition.provide_wger_client", forbidden)
    monkeypatch.setattr(
        di_container,
        "provide_telegram_client",
        lambda: SimpleNamespace(send_message=forbidden),
    )
    monkeypatch.setattr(di_container, "provide_withings_client", health._Withings)
    monkeypatch.setattr(
        di_container, "provide_apple_health_ingestor", lambda **kw: apple
    )
    monkeypatch.setattr(di_container, "provide_apple_dropbox_client", object)
    monkeypatch.setattr(dal, "refresh_actual_view", forbidden)
    monkeypatch.setattr(dal, "refresh_daily_summary", forbidden)
    with runtime.pool.connection() as conn:
        conn.execute(
            """INSERT INTO nutrition_log
          (profile_id,dedupe_fingerprint,eaten_at,local_date,protein_g,carbs_g,fat_g,calories_est,source,confidence,raw_payload_json)
          SELECT %s,d::text,d,d::date,22,84,16,700,'test','high','{}'
          FROM generate_series('2026-09-13'::date,'2026-09-17'::date,'1 day') d""",
            (runtime.a,),
        )
        conn.execute(
            "INSERT INTO withings_daily(date,profile_id,weight_kg) VALUES ('2026-09-15',%s,81)",
            (runtime.a,),
        )
        conn.execute(
            """WITH kind AS (INSERT INTO "WorkoutType"(name) VALUES ('Test Run') RETURNING type_id),
           device AS (INSERT INTO "Device"(name) VALUES ('runner') RETURNING device_id)
           INSERT INTO "Workout"(workout_id,profile_id,type_id,device_id,start_time,end_time,duration_sec,total_distance_km)
           SELECT gen_random_uuid(),%s,type_id,device_id,'2026-09-15 08:00','2026-09-15 08:30',1800,5 FROM kind,device""",
            (runtime.a,),
        )
    metrics = MetricsService(
        dal, profile_service=ProfileService(PostgresProfileRepository(runtime.pool))
    )
    report = metrics.recent_workouts(
        7, "2026-09-20", principal=local_principal(), profile_slug="a"
    )
    assert len(report["running"]) == 1 and not report["strength"]
    assert report["completed_history"]["status"] == "unavailable"
    from datetime import date

    day = date(2026, 9, 15)
    assert dal.get_health_history_for_profile(runtime.a, day, day)[0]["weight_kg"] == 81
    service = ApplicationJobService(
        PostgresApplicationJobRepository(runtime.pool), start_recovery=False
    )
    executed = set()
    try:
        for day, operation in [
            (14, "startup"),
            *((d, "daily") for d in range(14, 19)),
            (20, "sunday_review"),
        ]:
            now = datetime(2026, 9, day, 17, tzinfo=timezone.utc)
            saved = next(
                t
                for t in scheduled_targets(operation, repository=repo, now=now)
                if t.profile_id == runtime.a
            )
            assert saved.actor["workout_phase"] == f"{phase}:2026-09-10"
            executed.add(saved.id)
            result = run_target(saved, job_service=service)
            if operation == "daily":
                assert not result.sent and "700 kcal" in result.report
            elif operation == "startup":
                assert (
                    result.success and result.source_statuses["JEFIT"] == "unavailable"
                )
            else:
                assert (
                    not result.rollover_triggered
                    and result.calibration.validation is None
                )
        assert [p.id for p in apple.profiles] == [runtime.a] * 6
        assert len(executed) == 7
        assert {
            str(job.command_target_id)
            for job in service.list_recent_jobs()
            if job.status == "succeeded"
        } == executed
        assert snapshot(runtime.dsn, tables) == baseline
    finally:
        service.close(wait=True)


def test_existing_plan_is_retained_and_only_running_is_presented(runtime):
    from pete_e.application.composition import provide_plan_generation_context_assembler
    from pete_e.application.services import PlanService, WgerExportService
    from pete_e.application.wger_week_replacement import run_wger_week_replacement
    from tests.integration.test_readiness_adjustment_integration import _apply_args

    with runtime.pool.connection() as conn:
        plan = conn.execute(
            "INSERT INTO training_plans(profile_id,start_date,weeks,is_active) VALUES (%s,%s,1,true) RETURNING id",
            (runtime.a, history.START),
        ).fetchone()[0]
        week = conn.execute(
            "INSERT INTO training_plan_weeks(plan_id,week_number) VALUES (%s,1) RETURNING id",
            (plan,),
        ).fetchone()[0]
        conn.execute(
            """INSERT INTO training_plan_workouts(week_id,day_of_week,sets,baseline_sets,reps,rir,baseline_rir,is_cardio,comment)
           VALUES (%s,1,5,5,5,2,2,false,'Lift'),(%s,1,1,1,1,2,2,true,'Run')""",
            (week, week),
        )
    stage(runtime)
    dal = PostgresDal(runtime.pool)
    columns, rows = dal.get_plan_for_week_for_profile(runtime.a, history.START)
    assert [row[columns.index("exercise_name")] for row in rows] == ["Run"]
    with pytest.raises(ValueError):
        dal.apply_plan_adjustment(**_apply_args(plan))
    snapshot = provide_plan_generation_context_assembler(dal=dal).assemble_for_profile(
        profile_id=runtime.a, generation_date=history.END
    )
    assert not snapshot.training_maxes and snapshot.observed_history.evidence is None
    assert snapshot.diagnostics()["version"] == 2
    with pytest.raises(ValueError, match="disabled"):
        PlanService(dal).create_and_persist_531_block(history.END, context=snapshot)
    with pytest.raises(ValueError, match="disabled"):
        WgerExportService(dal).export_plan_week(plan, 1, history.START)
    assert history.query(
        runtime,
        "SELECT sets FROM training_plan_workouts WHERE week_id=%s ORDER BY id",
        (week,),
    ) == [(5,), (1,)]
    with pytest.raises(ValueError, match="disabled"):
        run_wger_week_replacement(
            week_start=history.START,
            profile_id=runtime.a,
            dal_factory=lambda: PostgresDal(runtime.pool),
            wger_client_factory=lambda: pytest.fail("Wger constructed"),
        )


@pytest.mark.parametrize("rollback", [False, True])
def test_independent_source_drain(runtime, rollback):
    wger = history.source(runtime, runtime.a)
    jefit = observations.identity.bind(
        observations.identity.service(runtime), runtime.a
    )
    if rollback:
        stage(runtime)
    dal = PostgresDal(runtime.pool)
    before = dal.get_workout_switch(runtime.a)
    for source in (wger, jefit):
        with runtime.repository.lease(source, history_end=history.START):
            with pytest.raises(psycopg.errors.LockNotAvailable):
                stage(runtime, rollback=rollback)
            assert dal.get_workout_switch(runtime.a) == before
    sibling = connections.activate(runtime, connections.binding(runtime.b))
    with runtime.repository.lease(sibling):
        stage(runtime, rollback=rollback)
    assert dal.get_workout_switch(runtime.a).rolled_back == rollback


@pytest.mark.parametrize("rollback", [False, True])
@pytest.mark.parametrize("barrier", ["application_jobs", "profile_command_deliveries"])
def test_undrained_work(runtime, rollback, barrier):
    actor = user(runtime, runtime.a)
    destination = recipient(runtime, actor, runtime.a)
    if rollback:
        stage(runtime)
    saved = target(runtime, profile=runtime.a, principal=actor, operation="daily")
    with runtime.pool.connection() as conn:
        if barrier == "application_jobs":
            conn.execute(
                """INSERT INTO application_jobs(id,operation,status,request_id,correlation_id,command_target_id,requester_user_id)
                   VALUES ('worker','daily','queued','r','c',%s,%s)""",
                (saved.id, actor.user.id),
            )
        else:
            conn.execute(
                """INSERT INTO profile_command_deliveries(target_id,profile_id,recipient_id,message_key,body)
                   VALUES (%s,%s,%s,'summary','Synthetic')""",
                (saved.id, runtime.a, destination["id"]),
            )
    before = snapshot(
        runtime.dsn, (barrier, "workout_source_fences", "workout_source_rollbacks")
    )
    with pytest.raises(RuntimeError, match=barrier):
        stage(runtime, rollback=rollback)
    assert snapshot(runtime.dsn, before) == before
    if barrier == "application_jobs":
        jobs = PostgresApplicationJobRepository(runtime.pool)
        job = jobs.claim("worker", worker_id="synthetic", lease_seconds=60)
        assert job
        with pytest.raises(RuntimeError, match=barrier):
            stage(runtime, rollback=rollback)
        assert jobs.acquire_high_risk_operation_lock(
            operation="daily",
            job_id=job.id,
            worker_id="synthetic",
            ownership_token=job.ownership_token,
            lease_seconds=60,
        )
        with pytest.raises(RuntimeError, match="application_operation_locks"):
            stage(runtime, rollback=rollback)


def test_unknown_export_prevents_staging(runtime):
    source = exports.configured(runtime, runtime.a)
    server = exports.WgerServer()
    server.fail_after = ("POST", "routine")
    with pytest.raises(exports.ExportOutcomeUnknown):
        exports.submit(
            exports.engine(runtime, source, server),
            exports.plan(runtime, runtime.a),
            key="unknown",
        )
    before = snapshot(runtime.dsn, ("wger_export_intents", "wger_export_operations"))
    assert all(before.values())
    with pytest.raises(RuntimeError, match="wger_export_intents"):
        stage(runtime)
    assert snapshot(runtime.dsn, before) == before
    assert PostgresDal(runtime.pool).get_workout_switch(runtime.a) is None
