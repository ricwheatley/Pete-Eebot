"""Only the guarded disposable database factory can stage these rehearsals."""

from datetime import datetime, timezone
from types import SimpleNamespace

import psycopg
import pytest

from pete_e.application.api_services import MetricsService
from pete_e.application.exceptions import ConflictError
from pete_e.application.jobs import ApplicationJobService
from pete_e.application.profile_commands import run_target, local_principal
from pete_e.application.profile_service import ProfileService
from pete_e.cli.profile_jobs import scheduled_targets
from pete_e.domain.provider_connection import ConnectionUnavailable
from pete_e.infrastructure import di_container
from pete_e.infrastructure.command_target_repository import CommandTargetRepository
from pete_e.infrastructure.job_repository import PostgresApplicationJobRepository
from pete_e.infrastructure.postgres_dal import PostgresDal
from pete_e.infrastructure.profile_repository import PostgresProfileRepository
from pete_e.infrastructure.schema_migrations import upgrade_database
from tests import test_daily_sync_service as health
from tests.integration import test_jefit_import as observations
from tests.integration import test_wger_evidence_integration as history
from tests.integration.test_profile_commands_integration import target

runtime = history.runtime
pytestmark = pytest.mark.integration


def test_populated_backup_restore_and_upgrade(disposable_database_factory):
    create = disposable_database_factory
    dsn = create("before")
    upgrade_database(dsn, target_revision="20261215_j03_evidence")
    ledger = "SELECT revision,checksum FROM petee_schema_migrations ORDER BY position"
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "INSERT INTO application_jobs(id,operation,status,request_id,correlation_id) VALUES ('old','sync','failed','r','c')"
        )
        before = conn.execute(ledger).fetchall()
        owner = conn.execute(
            """INSERT INTO user_profiles(slug,display_name,timezone)
            VALUES ('rehearsal','Synthetic','Europe/London') RETURNING id"""
        ).fetchone()[0]
    backup = create("backup", template_dsn=dsn)
    restored = create("restore", template_dsn=backup)
    for database in (dsn, restored):
        upgrade_database(database)
        upgrade_database(database)
        with psycopg.connect(database) as conn:
            assert conn.execute(ledger).fetchall()[:-1] == before
            assert conn.execute(
                "SELECT status FROM application_jobs WHERE id='old'"
            ).fetchone() == ("failed",)
            assert not conn.execute("SELECT * FROM workout_source_fences").fetchall()

    from psycopg_pool import ConnectionPool

    with ConnectionPool(dsn, min_size=1, max_size=3) as pool:
        fixture = SimpleNamespace(pool=pool, a=owner)
        stage(fixture)
        during = target(fixture, profile=owner, operation="sync")
        stage(fixture, rollback=True)
        with pytest.raises(ConflictError):
            CommandTargetRepository(pool).authorize_execution(during.id)
        assert PostgresDal(pool).get_workout_switch(owner).rolled_back
    with psycopg.connect(restored) as conn:
        assert not conn.execute("SELECT FROM workout_source_fences").fetchall()
        assert conn.execute(
            "SELECT slug FROM user_profiles WHERE id=%s", (owner,)
        ).fetchone() == ("rehearsal",)


def stage(runtime, *, rollback=False):
    with runtime.pool.connection() as conn:
        assert conn.execute("SELECT pg_try_advisory_xact_lock(1600160016)").fetchone()[
            0
        ]
        assert conn.execute(
            "SELECT pg_try_advisory_xact_lock(160016,%s)", (runtime.a,)
        ).fetchone()[0]
        for query in (
            "SELECT FROM application_jobs WHERE status IN ('queued','running')",
            "SELECT FROM application_operation_locks",
            "SELECT FROM profile_command_deliveries WHERE status='pending'",
            "SELECT FROM wger_export_intents WHERE phase NOT IN ('complete','aborted')",
            "SELECT FROM wger_export_operations WHERE state='pending'",
        ):
            assert not conn.execute(query).fetchall()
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
        with pytest.raises(AssertionError):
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
    from pete_e.application import sync
    from tenacity import wait_none

    monkeypatch.setattr(sync, "wait_exponential", lambda *args, **kwargs: wait_none())
    monkeypatch.setattr(sync, "wait_random", lambda *args, **kwargs: wait_none())
    stage(runtime)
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
    from datetime import date

    day = date(2026, 9, 15)
    assert dal.get_health_history_for_profile(runtime.a, day, day)[0]["weight_kg"] == 81
    service = ApplicationJobService(
        PostgresApplicationJobRepository(runtime.pool), start_recovery=False
    )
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
        assert all(job.status == "succeeded" for job in service.list_recent_jobs())
        for table in (
            "training_plans",
            "profile_command_deliveries",
            "wger_export_operations",
            "wger_evidence_imports",
            "jefit_imports",
        ):
            assert not history.query(runtime, f"SELECT * FROM {table}")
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
