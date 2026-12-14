"""Real PostgreSQL authority, retention and retry proof; transports are synthetic."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from threading import Event
from uuid import uuid4

import psycopg
import pytest

from pete_e.application.exceptions import ConflictError, NotFoundError, ForbiddenError
from pete_e.application.jobs import ApplicationJobService
from pete_e.application.profile_commands import local_principal, run_target
from pete_e.domain.auth import AuthenticatedPrincipal
from pete_e.domain.command_target import current_target, local_today
from pete_e.infrastructure.command_target_repository import CommandTargetRepository
from pete_e.infrastructure.job_repository import PostgresApplicationJobRepository
from pete_e.infrastructure.profile_repository import PostgresProfileRepository
from pete_e.infrastructure.user_repository import PostgresUserRepository
from pete_e.infrastructure.schema_migrations import upgrade_database, inspect_database
from tests.integration import test_wger_evidence_integration as support

runtime = support.runtime
pytestmark = pytest.mark.integration
NOW = datetime(2026, 9, 10, 23, 30, tzinfo=timezone.utc)


def user(runtime, profile_id, *, role="operator", suffix="one"):
    with runtime.pool.connection() as conn:
        uid = conn.execute(
            "INSERT INTO auth_users(username,username_normalized,password_hash) VALUES (%s,%s,'synthetic') RETURNING id",
            (suffix, suffix),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO auth_user_roles(user_id,role_name) VALUES (%s,%s)", (uid, role)
        )
        if profile_id:
            conn.execute(
                "INSERT INTO auth_user_profiles(user_id,profile_id) VALUES (%s,%s)",
                (uid, profile_id),
            )
    return AuthenticatedPrincipal.for_user(
        PostgresUserRepository(runtime.pool).get_user_by_id(uid)
    )


def target(
    runtime,
    *,
    profile=None,
    principal=None,
    identity=None,
    operation="message_preview",
    parameters=None,
):
    return CommandTargetRepository(runtime.pool).prepare(
        principal=principal or local_principal(),
        operation=operation,
        parameters=parameters or {},
        target_id=identity,
        profile_id=profile,
        now=NOW,
    )


def recipient(runtime, principal, profile):
    owner = user(runtime, None, role="owner", suffix="owner-" + uuid4().hex)
    return CommandTargetRepository(runtime.pool).bind_recipient(
        principal=owner,
        profile_id=profile,
        user_id=principal.user.id,
        bot_id="99",
        telegram_user_id="123",
        chat_id="123",
    )


def test_upgrade_retains_history_and_creates_no_authority(disposable_database_factory):
    dsn = disposable_database_factory("commandretention")
    upgrade_database(dsn, target_revision="20260909_scoped_strength_completion")
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "INSERT INTO application_jobs(id,operation,status,request_id,correlation_id) VALUES ('legacy','sync','queued','r','c')"
        )
        conn.execute(
            "INSERT INTO training_max(lift_code,tm_kg,measured_at,source) VALUES ('SQUAT',100,'2026-01-01','legacy')"
        )
        before = conn.execute(
            "SELECT revision,checksum FROM petee_schema_migrations ORDER BY position"
        ).fetchall()
    upgrade_database(dsn)
    upgrade_database(dsn)
    with psycopg.connect(dsn) as conn:
        assert conn.execute(
            "SELECT command_target_id FROM application_jobs WHERE id='legacy'"
        ).fetchone() == (None,)
        assert conn.execute(
            "SELECT count(*) FROM profile_command_targets"
        ).fetchone() == (0,)
        assert conn.execute(
            "SELECT count(*) FROM profile_delivery_recipients"
        ).fetchone() == (0,)
        assert (
            conn.execute(
                "SELECT tm_kg FROM training_max WHERE source='legacy'"
            ).fetchone()[0]
            == 100
        )
        assert (
            conn.execute(
                "SELECT revision,checksum FROM petee_schema_migrations ORDER BY position LIMIT 38"
            ).fetchall()
            == before
        )
    assert (
        inspect_database(dsn).current_revision == "20261221_repeat_summary"
    )


def test_assignment_authority_before_persistence_and_live_revocation(runtime):
    actor = user(runtime, runtime.a)
    repo = CommandTargetRepository(runtime.pool)
    with pytest.raises(NotFoundError):
        target(runtime, profile=runtime.b, principal=actor)
    with runtime.pool.connection() as conn:
        assert (
            conn.execute("SELECT count(*) FROM profile_command_targets").fetchone()[0]
            == 0
        )
    saved = target(runtime, profile=runtime.a, principal=actor)
    with runtime.pool.connection() as conn:
        conn.execute(
            "DELETE FROM auth_user_profiles WHERE user_id=%s", (actor.user.id,)
        )
    with pytest.raises(NotFoundError), repo.execution(saved.id):
        pytest.fail("Revoked authority executed")
    with pytest.raises(NotFoundError):
        repo.authorize_visibility(saved.id, actor)


@pytest.mark.parametrize("change", ["inactive", "role", "user"])
def test_lifecycle_changes_do_not_redirect(runtime, change):
    actor = user(runtime, runtime.a)
    saved = target(runtime, profile=runtime.a, principal=actor)
    with runtime.pool.connection() as conn:
        if change == "inactive":
            conn.execute(
                "UPDATE user_profiles SET is_active=false,is_default=false WHERE id=%s",
                (runtime.a,),
            )
        elif change == "role":
            conn.execute(
                "DELETE FROM auth_user_roles WHERE user_id=%s", (actor.user.id,)
            )
        else:
            conn.execute(
                "UPDATE auth_users SET is_active=false WHERE id=%s", (actor.user.id,)
            )
    with pytest.raises(NotFoundError), CommandTargetRepository(runtime.pool).execution(
        saved.id
    ):
        pytest.fail("Revoked command ran")


def test_default_timezone_date_changes_and_exact_input_retries(runtime):
    saved = target(runtime)
    assert saved.profile_id == runtime.a and saved.local_date == date(2026, 9, 11)
    with runtime.pool.connection() as conn:
        conn.execute("UPDATE user_profiles SET is_default=false")
        conn.execute(
            "UPDATE user_profiles SET is_default=true WHERE id=%s", (runtime.b,)
        )
        conn.execute(
            "UPDATE user_profiles SET timezone='America/Los_Angeles' WHERE id=%s",
            (runtime.a,),
        )
    retry = target(runtime, identity=saved.id)
    assert retry == saved
    with CommandTargetRepository(runtime.pool).execution(saved.id):
        assert local_today() == date(2026, 9, 11)
        assert current_target().profile_id == runtime.a
        assert (
            PostgresProfileRepository(runtime.pool).get_default_profile().id
            == runtime.a
        )
        assert support.PostgresDal(runtime.pool).get_default_profile_id() == runtime.a
    with pytest.raises(ConflictError):
        target(runtime, identity=saved.id, profile=runtime.b)
    with pytest.raises(ConflictError):
        target(runtime, identity=saved.id, parameters={"different": True})
    assert target(runtime).profile_id == runtime.b


def test_connection_snapshot_disconnect_and_late_binding(runtime):
    a = support.source(runtime, runtime.a)
    saved = target(runtime, profile=runtime.a)
    assert saved.connections == {"wger": str(a.id)}
    runtime.repository.disconnect(a)
    with CommandTargetRepository(runtime.pool).execution(saved.id):
        selected = runtime.repository.select("wger")
        assert selected.id == a.id
        with pytest.raises(support.ConnectionUnavailable), runtime.repository.lease(
            selected
        ):
            pytest.fail("Disconnected source ran")
        with pytest.raises(support.ConnectionUnavailable):
            runtime.repository.select("withings")
        with pytest.raises(support.ConnectionUnavailable):
            runtime.repository.select("wger", profile_id=runtime.b)


def test_retained_constraints_reject_reparenting_and_cross_source(runtime):
    a = support.source(runtime, runtime.a)
    saved = target(runtime, profile=runtime.a)
    for statement, args in [
        (
            "UPDATE profile_command_targets SET profile_id=%s WHERE id=%s",
            (runtime.b, saved.id),
        ),
        ("DELETE FROM profile_command_targets WHERE id=%s", (saved.id,)),
        (
            "INSERT INTO profile_command_targets SELECT %s, %s, initial_plan_id,actor_key,actor,operation,parameters,timezone_name,local_date,connections,recipients,created_at FROM profile_command_targets WHERE id=%s",
            (uuid4(), runtime.b, saved.id),
        ),
        (
            "INSERT INTO application_jobs(id,operation,status,request_id,correlation_id,command_target_id) VALUES ('wrong','plan','queued','r','c',%s)",
            (saved.id,),
        ),
    ]:
        with pytest.raises(psycopg.Error), runtime.pool.connection() as conn:
            conn.execute(statement, args)
    assert CommandTargetRepository(runtime.pool).get(saved.id).connections[
        "wger"
    ] == str(a.id)


def test_durable_job_failure_retry_and_success_receipt(runtime):
    saved = target(runtime, profile=runtime.a)
    calls = []
    service = ApplicationJobService(
        PostgresApplicationJobRepository(runtime.pool), start_recovery=False
    )
    try:

        def fail():
            calls.append(current_target().profile_id)
            raise RuntimeError("synthetic failure")

        with pytest.raises(RuntimeError):
            run_target(saved, callback=fail, job_service=service)
        assert (
            run_target(
                saved,
                callback=lambda: calls.append(current_target().profile_id),
                job_service=service,
            )
            is None
        )
        run_target(
            saved,
            callback=lambda: pytest.fail("Succeeded request reexecuted"),
            job_service=service,
        )
        assert calls == [runtime.a, runtime.a]
        jobs = service.list_recent_jobs()
        assert {j.status for j in jobs} == {"failed", "succeeded"}
        assert {j.command_target_id for j in jobs} == {saved.id}
    finally:
        service.close(wait=True)


def test_execution_locks_block_same_profile_and_revocation_allow_other(runtime):
    repo = CommandTargetRepository(runtime.pool)
    a = target(runtime, profile=runtime.a)
    b = target(runtime, profile=runtime.b)
    entered, release, started, other = Event(), Event(), Event(), Event()

    def hold():
        with repo.execution(a.id):
            entered.set()
            assert release.wait(8)

    def same():
        started.set()
        with repo.execution(a.id):
            return "same"

    def independent():
        with repo.execution(b.id):
            other.set()

    with ThreadPoolExecutor(3) as executor:
        first = executor.submit(hold)
        assert entered.wait(3)
        second = executor.submit(same)
        assert started.wait(3)
        third = executor.submit(independent)
        assert other.wait(3) and not second.done()
        release.set()
        assert second.result(3) == "same"
        first.result(3)
        third.result(3)


def test_delivery_exact_retries_freeze_body_recipient_and_date(runtime):
    actor = user(runtime, runtime.a)
    rec = recipient(runtime, actor, runtime.a)
    saved = target(runtime, profile=runtime.a, principal=actor)
    sent = []
    repo = CommandTargetRepository(runtime.pool)

    def send(body, **kwargs):
        sent.append((body, kwargs["chat_id"]))
        return True

    with repo.execution(saved.id):
        repo.deliver(
            saved,
            "original",
            message_key="summary",
            sender=send,
            bot_identity=lambda: "99",
        )
    with runtime.pool.connection() as conn:
        conn.execute(
            "UPDATE user_profiles SET is_default=false,timezone='Pacific/Honolulu'"
        )
    with repo.execution(saved.id):
        repo.deliver(
            saved,
            "changed" * 1000,
            message_key="summary",
            sender=send,
            bot_identity=lambda: "99",
        )
    assert sent == [("original", "123")]
    assert repo.get(saved.id).recipients == (str(rec["id"]),)
    assert repo.get(saved.id).local_date == saved.local_date


def test_unknown_delivery_is_retained_and_other_profile_independent(runtime):
    actor = user(runtime, runtime.a)
    recipient(runtime, actor, runtime.a)
    saved = target(runtime, profile=runtime.a, principal=actor)
    repo = CommandTargetRepository(runtime.pool)
    with repo.execution(saved.id), pytest.raises(ConflictError):
        repo.deliver(
            saved,
            "body",
            message_key="summary",
            sender=lambda *a, **kw: False,
            bot_identity=lambda: "99",
        )
    with repo.execution(saved.id), pytest.raises(ConflictError):
        repo.deliver(
            saved,
            "body",
            message_key="summary",
            sender=lambda *a, **kw: pytest.fail("Unknown send repeated"),
            bot_identity=lambda: "99",
        )
    with repo.execution(target(runtime, profile=runtime.b).id):
        assert current_target().profile_id == runtime.b
    with runtime.pool.connection() as conn:
        assert conn.execute(
            "SELECT status FROM profile_command_deliveries"
        ).fetchone() == ("pending",)


@pytest.mark.parametrize("change", ["recipient", "assignment", "bot"])
def test_delivery_rechecks_authorized_recipient(runtime, change):
    actor = user(runtime, runtime.a)
    rec = recipient(runtime, actor, runtime.a)
    saved = target(runtime, profile=runtime.a)
    with runtime.pool.connection() as conn:
        if change == "recipient":
            conn.execute(
                "UPDATE profile_delivery_recipients SET active=false WHERE id=%s",
                (rec["id"],),
            )
        if change == "assignment":
            conn.execute(
                "DELETE FROM auth_user_profiles WHERE user_id=%s", (actor.user.id,)
            )
    with pytest.raises((ForbiddenError, NotFoundError)), CommandTargetRepository(
        runtime.pool
    ).execution(saved.id):
        CommandTargetRepository(runtime.pool).deliver(
            saved,
            "body",
            message_key="summary",
            sender=lambda *a, **kw: pytest.fail("Unauthorized delivery"),
            bot_identity=lambda: "wrong" if change == "bot" else "99",
        )


def test_telegram_authorizes_bot_sender_chat_profile_not_chat_alone(runtime):
    actor = user(runtime, runtime.a)
    rec = recipient(runtime, actor, runtime.a)
    repo = CommandTargetRepository(runtime.pool)
    assert (
        repo.telegram_target(
            bot_id="99", user_id="123", chat_id="123", profile_slug="a"
        )["id"]
        == rec["id"]
    )
    for kwargs in [
        dict(bot_id="98", user_id="123", chat_id="123", profile_slug="a"),
        dict(bot_id="99", user_id="456", chat_id="123", profile_slug="a"),
        dict(bot_id="99", user_id="123", chat_id="123", profile_slug="b"),
    ]:
        with pytest.raises(ForbiddenError):
            repo.telegram_target(**kwargs)


def test_schedule_local_slots_default_changes_and_preparation_failure_isolation(
    runtime,
):
    from pete_e.cli.profile_jobs import scheduled_targets

    with runtime.pool.connection() as conn:
        conn.execute(
            "UPDATE user_profiles SET is_active=false,is_default=false WHERE id NOT IN (%s,%s)",
            (runtime.a, runtime.b),
        )
        conn.execute(
            "UPDATE user_profiles SET timezone='Pacific/Honolulu' WHERE id=%s",
            (runtime.b,),
        )
    repo = CommandTargetRepository(runtime.pool)
    instant = datetime(2026, 9, 14, 5, 0, tzinfo=timezone.utc)
    first = list(scheduled_targets("daily", repository=repo, now=instant))
    assert [t.profile_id for t in first] == [
        runtime.a
    ]  # Monday 06:00 versus Sunday 19:00
    with runtime.pool.connection() as conn:
        conn.execute("UPDATE user_profiles SET is_default=false")
        conn.execute(
            "UPDATE user_profiles SET is_default=true WHERE id=%s", (runtime.b,)
        )
    assert list(scheduled_targets("daily", repository=repo, now=instant)) == first
    later = list(
        scheduled_targets(
            "daily", repository=repo, now=datetime(2026, 9, 14, 16, tzinfo=timezone.utc)
        )
    )
    assert {t.profile_id for t in later} == {runtime.a, runtime.b}
    assert later[0].id == first[0].id
    prepare = repo.prepare

    def failing(**kw):
        if kw["profile_id"] == runtime.a:
            raise RuntimeError("synthetic profile failure")
        return prepare(**kw)

    repo.prepare = failing
    errors = []
    isolated = list(
        scheduled_targets(
            "daily",
            repository=repo,
            now=datetime(2026, 9, 14, 16, tzinfo=timezone.utc),
            on_error=lambda p, e: errors.append(p),
        )
    )
    assert [t.profile_id for t in isolated] == [runtime.b] and errors == [runtime.a]


def test_job_workers_protect_profile_and_global_resources(runtime):
    runtime.pool.resize(1, 16)
    first = ApplicationJobService(
        PostgresApplicationJobRepository(runtime.pool), start_recovery=False
    )
    second = ApplicationJobService(
        PostgresApplicationJobRepository(runtime.pool), start_recovery=False
    )
    entered, release = Event(), Event()
    a, b = target(runtime, profile=runtime.a), target(runtime, profile=runtime.b)

    def hold():
        entered.set()
        assert release.wait(10)

    try:
        with ThreadPoolExecutor(2) as threads:
            running = threads.submit(run_target, a, callback=hold, job_service=first)
            assert entered.wait(3)
            try:
                assert (
                    run_target(
                        b,
                        callback=lambda: current_target().profile_id,
                        job_service=second,
                    )
                    == runtime.b
                )
                with pytest.raises(Exception, match="already running"):
                    run_target(
                        target(runtime, profile=runtime.a),
                        callback=lambda: pytest.fail("overlap"),
                        job_service=second,
                    )
                with pytest.raises(Exception, match="already running"):
                    second.run_callback(
                        job_id="global",
                        operation="deploy",
                        callback=lambda: pytest.fail("global overlap"),
                        requester=None,
                        request_id="r",
                        correlation_id="r",
                        request_summary={},
                        timeout_seconds=None,
                    )
            finally:
                release.set()
            running.result(3)
    finally:
        release.set()
        first.close(wait=True)
        second.close(wait=True)


def test_assignment_revocation_waits_for_running_command_then_denies_retry(runtime):
    runtime.pool.resize(1, 12)
    actor = user(runtime, runtime.a)
    saved = target(runtime, profile=runtime.a, principal=actor)
    started = Event()
    repo = CommandTargetRepository(runtime.pool)

    def revoke():
        with runtime.pool.connection() as conn:
            started.set()
            conn.execute(
                "DELETE FROM auth_user_profiles WHERE user_id=%s", (actor.user.id,)
            )

    with ThreadPoolExecutor(1) as thread:
        with repo.execution(saved.id):
            future = thread.submit(revoke)
            assert started.wait(2)
            assert not future.done()
        future.result(3)
    with pytest.raises(NotFoundError):
        repo.authorize_execution(saved.id)


def test_exact_command_import_retry_keeps_revision_and_observation_time(runtime):
    binding = support.source(runtime, runtime.a)
    saved = target(runtime, profile=runtime.a)
    ingestor = support.bound_ingestor(runtime, binding, [support.raw_log()])
    repo = CommandTargetRepository(runtime.pool)
    with repo.execution(saved.id):
        first = ingestor.ingest(start_date=support.START, end_date=support.END)
    assert first.success
    before = support.query(runtime, "SELECT id,observed_at FROM wger_evidence_imports")
    # The transport would now return a changed prescription outcome; exact retry
    # must return the retained receipt without inventing fresh observation evidence.
    ingestor._client.get_workout_logs = lambda *a: pytest.fail(
        "exact import retry fetched again"
    )
    with repo.execution(saved.id):
        repeated = ingestor.ingest(start_date=support.START, end_date=support.END)
    assert repeated.success and repeated.summary.import_id == first.summary.import_id
    assert (
        support.query(runtime, "SELECT id,observed_at FROM wger_evidence_imports")
        == before
    )


@pytest.mark.parametrize("switched", [False, True])
def test_http_and_cli_use_real_authorized_target_jobs(runtime, monkeypatch, switched):
    if switched:
        from tests.integration.test_workout_switch import stage

        stage(runtime)
    from types import SimpleNamespace
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from typer.testing import CliRunner
    from pete_e.api_errors import install_api_error_handlers
    from pete_e.api_routes import status_sync
    from pete_e.cli import messenger
    from pete_e.infrastructure import command_target_repository, job_repository
    from pete_e.application.sync import SyncResult

    actor = user(runtime, runtime.a)
    service = ApplicationJobService(
        PostgresApplicationJobRepository(runtime.pool), start_recovery=False
    )
    monkeypatch.setattr(command_target_repository, "get_pool", lambda: runtime.pool)
    monkeypatch.setattr(job_repository, "get_pool", lambda: runtime.pool)

    def authenticate(request, *a, **kw):
        request.state.auth_principal = actor
        request.state.auth_user = actor.user
        return actor

    monkeypatch.setattr(status_sync, "validate_api_key", authenticate)
    monkeypatch.setattr(status_sync, "get_job_service", lambda: service)
    monkeypatch.setattr(status_sync, "enforce_command_rate_limit", lambda *a: None)
    monkeypatch.setattr(status_sync, "audit_command_event", lambda *a, **kw: None)
    seen = []

    def sync(**kw):
        assert ("workout_phase" in current_target().actor) == switched
        seen.append(current_target())
        return SyncResult(True, 1, [], {}, "synthetic", [])

    monkeypatch.setattr(status_sync, "run_sync_with_retries", sync)
    app = FastAPI()
    install_api_error_handlers(app)
    app.include_router(status_sync.router)
    identity = str(uuid4())
    try:
        with TestClient(app) as client:
            assert client.post("/sync?profile=b").status_code == 404
            assert service.list_recent_jobs() == []
            response = client.post(
                "/sync?profile=a", headers={"Idempotency-Key": identity}
            )
            assert (
                response.status_code == 200
                and response.headers["X-Command-Target-ID"] == identity
            )
            with runtime.pool.connection() as conn:
                conn.execute("UPDATE user_profiles SET is_default=false")
                conn.execute(
                    "UPDATE user_profiles SET is_default=true WHERE id=%s", (runtime.b,)
                )
            retry = client.post("/sync", headers={"Idempotency-Key": identity})
            assert (
                retry.status_code == 409
                and retry.json()["error"]["code"] == "command_completed"
            )
            assert len(seen) == 1 and seen[0].profile_id == runtime.a
        cli_seen = []
        monkeypatch.setattr(
            messenger,
            "_build_orchestrator",
            lambda: SimpleNamespace(
                build_daily_summary_message=lambda target_date=None: cli_seen.append(
                    current_target()
                )
                or "Synthetic summary"
            ),
        )
        result = CliRunner().invoke(
            messenger.app, ["--profile-id", str(runtime.b), "message", "--summary"]
        )
        assert result.exit_code == 0, result.exception
        assert cli_seen[0].profile_id == runtime.b
        assert "Command target:" in result.stderr
        assert service.list_recent_jobs()[0].command_target_id == cli_seen[0].id
        from pete_e.application import sync as sync_module

        monkeypatch.setattr(messenger, "run_sync_with_retries", sync)
        monkeypatch.setattr(sync_module, "run_sync_with_retries", sync)
        result = CliRunner().invoke(
            messenger.app, ["--profile-id", str(runtime.a), "sync"]
        )
        assert result.exit_code == 0, result.exception
        assert service.list_recent_jobs()[0].status == "succeeded"
    finally:
        service.close(wait=True)


def test_listener_replay_uses_durable_identity_after_offset_loss(
    runtime, monkeypatch, tmp_path
):
    from pete_e.application.telegram_listener import TelegramCommandListener
    from pete_e.application import profile_commands
    from pete_e.infrastructure import command_target_repository

    actor = user(runtime, runtime.a)
    recipient(runtime, actor, runtime.a)
    monkeypatch.setattr(command_target_repository, "get_pool", lambda: runtime.pool)
    service = ApplicationJobService(
        PostgresApplicationJobRepository(runtime.pool), start_recovery=False
    )
    calls = []
    monkeypatch.setattr(
        profile_commands,
        "run_target",
        lambda saved: run_target(
            saved, callback=lambda: calls.append(current_target()), job_service=service
        ),
    )

    class Bot:
        def get_identity(self):
            return "99"

        def get_updates(self, **kw):
            return [
                {
                    "update_id": 2,
                    "message": {
                        "from": {"id": 123},
                        "chat": {"id": 123},
                        "text": "/summary a",
                    },
                }
            ]

    try:
        assert (
            TelegramCommandListener(
                offset_path=tmp_path / "first.json", telegram_client=Bot()
            ).listen_once()
            == 1
        )
        with runtime.pool.connection() as conn:
            conn.execute(
                "UPDATE user_profiles SET is_default=false,timezone='Pacific/Honolulu'"
            )
        assert (
            TelegramCommandListener(
                offset_path=tmp_path / "lost-offset.json", telegram_client=Bot()
            ).listen_once()
            == 1
        )
        assert len(calls) == 1 and calls[0].profile_id == runtime.a
        assert calls[0].actor["auth_scheme"] == "telegram"
        assert len(service.list_recent_jobs()) == 1
    finally:
        service.close(wait=True)


def test_owned_plan_receipt_is_atomic_and_cannot_reactivate_old_plan(runtime):
    from pete_e.application.services import PlanService

    saved = target(runtime, profile=runtime.a, operation="plan")
    dal = support.PostgresDal(runtime.pool)
    payload = {
        "start_date": date(2026, 9, 7),
        "weeks": 4,
        "plan_weeks": [{"week_number": 1, "workouts": []}],
    }
    with CommandTargetRepository(runtime.pool).execution(saved.id):
        plan_id = dal.save_full_plan_for_profile(runtime.a, payload)
        # Simulated lost post-commit response. Recovery must not regenerate or
        # rewrite episode prescriptions (nor access legacy training maxes).
        assert PlanService(dal)._retained_command_plan() == plan_id
        with pytest.raises(ValueError):
            dal.save_full_plan(payload)
        with pytest.raises(ValueError):
            dal.save_full_plan_for_profile(runtime.b, payload)
    with runtime.pool.connection() as conn:
        conn.execute(
            "UPDATE training_plans SET is_active=false WHERE id=%s", (plan_id,)
        )
    with CommandTargetRepository(runtime.pool).execution(saved.id), pytest.raises(
        ConflictError
    ):
        PlanService(dal)._retained_command_plan()


def test_subprocess_holds_its_own_barrier_and_inherits_exact_target(
    runtime, monkeypatch
):
    import sys
    import time
    from pathlib import Path

    runtime.pool.resize(1, 16)
    saved = target(runtime, profile=runtime.a)
    from psycopg.conninfo import conninfo_to_dict

    connection = conninfo_to_dict(runtime.dsn)
    for env, key in {
        "POSTGRES_USER": "user",
        "POSTGRES_PASSWORD": "password",
        "POSTGRES_HOST": "host",
        "POSTGRES_PORT": "port",
        "POSTGRES_DB": "dbname",
    }.items():
        monkeypatch.setenv(env, connection[key])
    monkeypatch.setenv(
        "DATABASE_URL",
        f"postgresql://{connection['user']}:{connection['password']}@{connection['host']}:{connection['port']}/{connection['dbname']}",
    )
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parents[2]))
    with runtime.pool.connection() as conn:
        conn.execute(
            "CREATE TABLE command_probe(profile_id bigint, local_date date, release boolean DEFAULT false)"
        )
    code = """
import time
from pete_e.application.profile_commands import inherited_target_scope
from pete_e.domain.command_target import current_target, local_today
from pete_e.infrastructure.postgres_dal import get_pool
with inherited_target_scope():
    with get_pool().connection() as conn:
        conn.execute('INSERT INTO command_probe(profile_id,local_date) VALUES (%s,%s)', (current_target().profile_id,local_today()))
    end=time.monotonic()+15
    while time.monotonic()<end:
        with get_pool().connection() as conn:
            if conn.execute('SELECT release FROM command_probe').fetchone()[0]:
                break
        time.sleep(.02)
    else:
        raise RuntimeError('test release timed out')
"""
    service = ApplicationJobService(
        PostgresApplicationJobRepository(runtime.pool), start_recovery=False
    )
    try:
        with ThreadPoolExecutor(1) as executor:
            future = executor.submit(
                service.run_subprocess,
                command=[sys.executable, "-c", code],
                job_id="child",
                operation=saved.operation,
                command_target=saved,
                requester=None,
                request_id="child",
                correlation_id="child",
                request_summary={},
                timeout_seconds=20,
            )
            try:
                deadline = time.monotonic() + 12
                observed = None
                while time.monotonic() < deadline:
                    with runtime.pool.connection() as conn:
                        observed = conn.execute(
                            "SELECT profile_id,local_date FROM command_probe"
                        ).fetchone()
                    if observed or future.done():
                        break
                    time.sleep(0.02)
                assert observed == (runtime.a, saved.local_date), service.get_job(
                    "child"
                ).stderr_summary
                with runtime.pool.connection() as conn:
                    assert conn.execute(
                        "SELECT pg_try_advisory_xact_lock(160016,%s)", (runtime.a,)
                    ).fetchone() == (False,)
                    assert conn.execute(
                        "SELECT pg_try_advisory_xact_lock(160016,%s)", (runtime.b,)
                    ).fetchone() == (True,)
            finally:
                with runtime.pool.connection() as conn:
                    conn.execute("UPDATE command_probe SET release=true")
            assert future.result(5)
            assert service.get_job("child").status == "succeeded"
    finally:
        service.close(wait=True)


def test_profile_commands_exclude_retained_global_personal_readers(runtime):
    from pete_e.application.composition import provide_plan_generation_context_assembler
    from pete_e.application.services import PlanService
    from pete_e.domain.prescription_validation import PrescriptionValidationError

    dal = support.PostgresDal(runtime.pool)
    with runtime.pool.connection() as conn:
        conn.execute(
            "INSERT INTO withings_daily(date,weight_kg) VALUES ('2026-09-10', 999)"
        )
        conn.execute(
            "INSERT INTO training_max(lift_code,tm_kg,measured_at,source) VALUES ('SQUAT',999,'2026-09-10','global')"
        )
    saved = target(runtime, profile=runtime.b)
    with CommandTargetRepository(runtime.pool).execution(saved.id):
        assert (
            dal.get_health_history_for_profile(
                runtime.b, date(2026, 9, 10), date(2026, 9, 10)
            )
            == []
        )
        assert dal.get_plan_for_day_for_profile(runtime.b, date(2026, 9, 10)) == (
            [],
            [],
        )
        from pete_e.application.running_goal import RunningGoalResolver
        from pete_e.domain.plan_generation_context import AthleteReference

        for outside in (None, runtime.a):
            with pytest.raises(ValueError, match="outside the command target"):
                RunningGoalResolver(settings_source=object()).resolve(
                    AthleteReference(outside, "unrelated")
                )
        assert not hasattr(dal, "get_historical_data")
        assert not hasattr(dal, "get_historical_metrics")
        with pytest.raises(ValueError):
            dal.get_plan_decision_trace_for_profile(runtime.a, 1, 1)
        with pytest.raises(ValueError):
            dal.update_nutrition_log_for_profile(None, 1, {})
        with pytest.raises(ValueError):
            dal.load_lift_log([1])
        with pytest.raises(ValueError):
            dal.get_latest_training_maxes()
        context = provide_plan_generation_context_assembler(dal=dal).assemble(
            generation_date=date(2026, 9, 14)
        )
        assert context.athlete_ref.profile_id == runtime.b
        assert context.copy_training_maxes() == {}
        assert not context.provenance.running_goal.available
        for generate in (
            PlanService(dal).create_and_persist_531_block,
            PlanService(dal).create_and_persist_strength_test_week,
        ):
            with pytest.raises(PrescriptionValidationError):
                generate(date(2026, 9, 14))


def test_rebinding_does_not_restore_revoked_telegram_commands(runtime):
    repo = CommandTargetRepository(runtime.pool)
    actor = user(runtime, runtime.a)
    other = user(runtime, runtime.a, suffix="second")
    first = recipient(runtime, actor, runtime.a)
    with pytest.raises(ConflictError):
        recipient(runtime, other, runtime.a)
    params = {"reply_recipient": str(first["id"])}
    with pytest.raises(ForbiddenError):
        target(runtime, principal=other, profile=runtime.a, parameters=params)
    saved = target(
        runtime,
        principal=actor,
        profile=runtime.a,
        operation="daily",
        parameters=params,
    )
    with runtime.pool.connection() as conn:
        conn.execute(
            "UPDATE profile_delivery_recipients SET active=false WHERE id=%s",
            (first["id"],),
        )
    new = recipient(runtime, actor, runtime.a)
    assert new["id"] != first["id"]
    with pytest.raises(ForbiddenError), repo.execution(saved.id):
        pytest.fail("Revoked sender dispatched a sync")


def test_replacement_rejects_a_new_same_date_plan(runtime):
    repo = CommandTargetRepository(runtime.pool)
    dal = support.PostgresDal(runtime.pool)
    payload = {
        "start_date": date(2026, 9, 7),
        "weeks": 4,
        "plan_weeks": [{"week_number": 1, "workouts": []}],
    }
    original = dal.save_full_plan_for_profile(runtime.a, payload)
    saved = target(
        runtime,
        operation="wger_week_replace",
        profile=runtime.a,
        parameters={"week_start": "2026-09-07"},
    )
    assert saved.initial_plan_id == original
    assert dal.save_full_plan_for_profile(runtime.a, payload) != original
    with pytest.raises(ConflictError, match="Active plan changed"), repo.execution(
        saved.id
    ):
        pytest.fail("Replacement redirected to new plan")


def test_command_composition_without_unrelated_provider_or_global_history(
    runtime, monkeypatch
):
    from pete_e.application.orchestrator import Orchestrator
    from pete_e.infrastructure import postgres_dal
    from pete_e.application import composition
    from pete_e.application.profile_command_dispatch import execute_saved
    from types import SimpleNamespace

    saved = target(runtime, profile=runtime.b, operation="message_resend")
    monkeypatch.setattr(postgres_dal, "get_pool", lambda: runtime.pool)
    monkeypatch.setattr(
        composition,
        "provide_wger_client",
        lambda **kw: pytest.fail("Unrequested source"),
    )
    monkeypatch.setattr(composition, "provide_coach_voice_service", lambda **kw: None)
    with CommandTargetRepository(runtime.pool).execution(saved.id):
        orch = Orchestrator()
        assert orch.dal.pool is runtime.pool
        assert (
            orch.profile_service.resolve_profile(principal=local_principal()).id
            == runtime.b
        )
        assert orch.weekly_plan_message_builder.build_message()
        assert orch.dal.get_recent_running_workouts_for_profile(runtime.b, days=7) == []
        assert (
            orch.dal.get_nutrition_logs_for_profile(runtime.b, saved.local_date) == []
        )
        monkeypatch.setattr(Orchestrator, "send_telegram_message", lambda *args: False)
        monkeypatch.setattr(
            composition,
            "provide_message_preview_service",
            lambda **kw: SimpleNamespace(
                preview=lambda *_: SimpleNamespace(message="test")
            ),
        )
        with pytest.raises(RuntimeError, match="not delivered"):
            execute_saved(saved)


def test_browser_assigned_job_visibility_and_revocation(runtime, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from pete_e.api_errors import install_api_error_handlers
    from pete_e.api_routes import dependencies, web
    from pete_e.infrastructure import command_target_repository
    from pete_e.application.sync import SyncResult

    actor = user(runtime, runtime.a)
    service = ApplicationJobService(
        PostgresApplicationJobRepository(runtime.pool), start_recovery=False
    )

    def role(request, role, *, require_csrf=False):
        if request.method == "POST":
            assert require_csrf
        request.state.auth_principal = actor
        request.state.auth_user = actor.user
        request.state.auth_scheme = "session"
        return actor.user

    monkeypatch.setattr(web, "require_role", role)
    monkeypatch.setattr(command_target_repository, "get_pool", lambda: runtime.pool)
    monkeypatch.setattr(dependencies, "get_job_service", lambda: service)
    monkeypatch.setattr(dependencies, "enforce_command_rate_limit", lambda *a: None)
    monkeypatch.setattr(dependencies, "audit_command_event", lambda *a, **kw: None)
    calls = []

    def sync(**kw):
        calls.append(current_target())
        return SyncResult(True, 1, [], {}, "synthetic", [])

    monkeypatch.setattr(web, "run_sync_with_retries", sync)
    app = FastAPI()
    install_api_error_handlers(app)
    app.include_router(web.router)
    path = "/console/operations/run-sync"
    payload = {
        "confirmation": web.COMMAND_CONFIRMATIONS["sync"],
        "request_key": str(uuid4()),
    }
    try:
        with TestClient(app) as client:
            assert client.post(path, json=dict(payload, profile="")).status_code == 400
            assert client.post(path, json=dict(payload, profile="b")).status_code == 404
            assert service.list_recent_jobs() == []
            result = client.post(path, json=dict(payload, profile="a"))
            assert result.status_code == 200, result.text
            job_id = result.json()["job_id"]
            job = service.get_job(job_id)
            assert (
                calls[0].profile_id == runtime.a
                and job.requester_user_id == actor.user.id
            )
            assert job.command_target_id == payload["request_key"]
            status = f"/console/jobs/{job_id}/status"
            assert client.get(status).status_code == 200
            with runtime.pool.connection() as conn:
                conn.execute(
                    "DELETE FROM auth_user_profiles WHERE user_id=%s", (actor.user.id,)
                )
            assert client.get(status).status_code == 404
            assert client.post(path, json=payload).status_code == 404
            assert len(calls) == 1
    finally:
        service.close(wait=True)


def test_cli_retry_preserves_slots_after_partial_delivery(runtime, monkeypatch):
    from typer.testing import CliRunner
    from pete_e.cli import messenger
    from pete_e.infrastructure import command_target_repository, job_repository
    from pete_e.infrastructure.telegram_client import TelegramClient
    from pete_e.domain.command_target import current_delivery_slot

    actor = user(runtime, runtime.a)
    recipient(runtime, actor, runtime.a)
    monkeypatch.setattr(command_target_repository, "get_pool", lambda: runtime.pool)
    monkeypatch.setattr(job_repository, "get_pool", lambda: runtime.pool)
    sent = []
    calls = []
    client = TelegramClient()
    monkeypatch.setattr(client, "get_identity", lambda: "99")
    monkeypatch.setattr(
        client,
        "_send_message",
        lambda body, chat_id: sent.append((body, chat_id, current_delivery_slot()))
        or True,
    )

    class Fake:
        def send_telegram_message(self, body):
            calls.append((current_target().profile_id, local_today()))
            if body == "trainer" and len(calls) == 2:
                return False
            return client.send_message(body)

    monkeypatch.setattr(messenger, "_build_orchestrator", Fake)
    monkeypatch.setattr(messenger, "build_daily_summary", lambda **kw: "summary")
    monkeypatch.setattr(messenger, "build_trainer_summary", lambda **kw: "trainer")
    key = str(uuid4())
    runner = CliRunner()
    first = runner.invoke(
        messenger.app,
        ["--request-key", key, "message", "--summary", "--trainer", "--send"],
    )
    assert first.exit_code == 1 and sent == [
        ("summary", "123", "summary")
    ], first.exception
    with runtime.pool.connection() as conn:
        conn.execute(
            "UPDATE user_profiles SET is_default=false, timezone='Pacific/Honolulu'"
        )
        conn.execute(
            "UPDATE user_profiles SET is_default=true WHERE id=%s", (runtime.b,)
        )
    retry = runner.invoke(messenger.app, ["profile-jobs", "retry", key])
    assert retry.exit_code == 0, retry.exception
    assert sent == [("summary", "123", "summary"), ("trainer", "123", "trainer")]
    assert len(calls) == 4 and len(set(calls)) == 1 and calls[0][0] == runtime.a
    assert runner.invoke(messenger.app, ["profile-jobs", "retry", key]).exit_code == 0
    assert len(calls) == 4


def test_api_key_rotation_cannot_upgrade_retained_machine_authority(
    runtime, monkeypatch
):
    from pete_e.infrastructure import command_target_repository

    actor = local_principal("primary-api-key", scheme="api_key")
    monkeypatch.setattr(command_target_repository, "_api_epoch", lambda: "first")
    saved = target(runtime, principal=actor, profile=runtime.a)
    monkeypatch.setattr(command_target_repository, "_api_epoch", lambda: "rotated")
    with pytest.raises(ForbiddenError):
        target(runtime, principal=actor, identity=saved.id)
    with pytest.raises(ForbiddenError), CommandTargetRepository(runtime.pool).execution(
        saved.id
    ):
        pytest.fail("Revoked key executed")


def test_schedule_failures_are_isolated_and_repeat_poll_does_not_send(
    runtime, monkeypatch
):
    from pete_e.cli import profile_jobs
    from pete_e.application import profile_command_dispatch
    from pete_e.infrastructure import command_target_repository, job_repository
    import typer

    with runtime.pool.connection() as conn:
        conn.execute(
            "UPDATE user_profiles SET is_active=false,is_default=false WHERE id NOT IN (%s,%s)",
            (runtime.a, runtime.b),
        )
    monkeypatch.setattr(command_target_repository, "get_pool", lambda: runtime.pool)
    monkeypatch.setattr(job_repository, "get_pool", lambda: runtime.pool)
    calls = []

    def sync(saved):
        calls.append(saved.profile_id)
        assert (
            saved.operation == "sync"
            and saved.profile_id == current_target().profile_id
        )
        if saved.profile_id == runtime.a:
            raise RuntimeError("synthetic outage")

    monkeypatch.setattr(profile_command_dispatch, "execute_saved", sync)
    with pytest.raises(typer.Exit):
        profile_jobs.scheduled("startup")
    profile_jobs.scheduled("startup")
    assert calls == [runtime.a, runtime.b]
    jobs = PostgresApplicationJobRepository(runtime.pool).list_recent()
    assert {j.status for j in jobs} == {"failed", "succeeded"} and len(jobs) == 2


def test_snapshot_uses_retained_calendar_and_owned_local_midnight(runtime):
    from pete_e.application.composition import provide_plan_generation_context_assembler

    repo = CommandTargetRepository(runtime.pool)
    assembler = provide_plan_generation_context_assembler(
        dal=support.PostgresDal(runtime.pool)
    )
    with runtime.pool.connection() as conn:
        conn.execute(
            "UPDATE user_profiles SET timezone='America/Los_Angeles' WHERE id=%s",
            (runtime.a,),
        )
    saved = target(runtime, profile=runtime.a)
    with runtime.pool.connection() as conn:
        conn.execute(
            "UPDATE user_profiles SET timezone='Pacific/Honolulu' WHERE id=%s",
            (runtime.a,),
        )
        conn.execute("""INSERT INTO "MetricType"(name,unit) VALUES ('step_count','count')
                        ON CONFLICT DO NOTHING""")
        conn.execute("""INSERT INTO "Device"(name) VALUES ('snapshot')""")
        for owner, instant, value in (
            (runtime.a, "2026-09-10 06:59:59+00", 0),
            (runtime.a, "2026-09-10 07:00:00+00", 777),
            (runtime.b, "2026-09-10 06:59:59+00", 888),
            (None, "2026-09-10 06:45:00+00", 999),
        ):
            conn.execute(
                """
                INSERT INTO "DailyMetric"(profile_id,metric_id,device_id,date,value)
                SELECT %s,metric_id,device_id,%s,%s FROM "MetricType","Device"
                WHERE "MetricType".name='step_count' AND "Device".name='snapshot'
            """,
                (owner, instant, value),
            )

    def snapshot():
        with repo.execution(saved.id):
            return assembler.assemble(generation_date=date(2026, 9, 14))

    context = snapshot()
    assert context.timezone_name == "America/Los_Angeles"
    assert context.observation_cutoff == date(2026, 9, 9)
    assert [(r["date"], r["steps"]) for r in context.recent_health_observations] == [
        (date(2026, 9, 9), 0)
    ]
    assert context.diagnostics()["observation_scope"] == "owned_only"
    assert context.snapshot_id == snapshot().snapshot_id
