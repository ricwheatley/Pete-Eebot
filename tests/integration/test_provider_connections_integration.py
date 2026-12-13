"""Real PostgreSQL lifecycle, transition, checkpoint and retry isolation."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
import json
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

import psycopg
from psycopg_pool import ConnectionPool
import pytest

from pete_e.application.provider_connections import ProviderConnectionService
from pete_e.domain.auth import AuthenticatedPrincipal, PROFILE_MANAGE_ALL_SCOPE
from pete_e.domain.daily_sync import DailySyncService
from pete_e.domain.provider_connection import ConnectionUnavailable, ProviderConnection
from pete_e.infrastructure.apple_writer import AppleHealthWriter
from pete_e.infrastructure.connection_credentials import ConnectionCredentials
from pete_e.infrastructure.connection_repository import PostgresConnectionRepository
from pete_e.infrastructure.postgres_dal import PostgresDal
from pete_e.infrastructure.schema_migrations import upgrade_database, inspect_database
from pete_e.infrastructure.withings_client import WithingsClient


pytestmark = pytest.mark.integration
PRINCIPAL = AuthenticatedPrincipal.for_machine(
    "test", auth_scheme="cli", scopes=(PROFILE_MANAGE_ALL_SCOPE,)
)
START = datetime(2026, 9, 1, tzinfo=timezone.utc)


@pytest.fixture
def runtime(disposable_database_factory, tmp_path, request):
    dsn = disposable_database_factory("connections")
    upgrade_database(dsn, target_revision=getattr(request, "param", "head"))
    with ConnectionPool(dsn, min_size=1, max_size=5) as pool:
        with pool.connection() as conn:
            conn.execute("UPDATE user_profiles SET is_default=false")
            a, b = [
                conn.execute(
                    "INSERT INTO user_profiles (slug,display_name,timezone,is_default) VALUES (%s,%s,'Europe/London',%s) RETURNING id",
                    (name, name, name == "a"),
                ).fetchone()[0]
                for name in ("a", "b")
            ]
        repository = PostgresConnectionRepository(pool)
        credentials = ConnectionCredentials(tmp_path / "secrets")
        yield SimpleNamespace(
            dsn=dsn,
            pool=pool,
            a=a,
            b=b,
            repository=repository,
            credentials=credentials,
            service=ProviderConnectionService(repository, credentials),
        )


def binding(profile_id, provider="withings", *, legacy=True, account=None):
    fields = {}
    if provider == "dropbox":
        fields = dict(
            namespace_id=f"namespace-{profile_id}",
            health_folder="/health",
            workouts_folder="/workouts",
            health_folder_id=f"id:health-{profile_id}",
            workouts_folder_id=f"id:workouts-{profile_id}",
            source_start_at=START.isoformat(),
        )
    if provider == "wger":
        fields = dict(installation_id=uuid4(), server_url="https://wger.example/api/v2")
    return ProviderConnection(
        uuid4(),
        profile_id,
        provider,
        account or str(profile_id),
        "Europe/London",
        legacy_default=legacy,
        connected=False,
        **fields,
    )


def tokens(owner, suffix="initial", *, expires=9999999999):
    return dict(
        userid=str(owner),
        client_id="app",
        client_secret="test-client-secret",
        access_token=f"access-{owner}-{suffix}",
        refresh_token=f"refresh-{owner}-{suffix}",
        expires_at=expires,
    )


def activate(runtime, source, credentials=None):
    saved = runtime.repository.register(source)
    runtime.service.rotate(
        principal=PRINCIPAL,
        binding=saved,
        credentials=credentials or tokens(source.account_id),
    )
    return runtime.repository.select(source.provider, connection_id=source.id)


def test_previous_head_upgrade_retains_history_and_does_not_bind_sources(
    disposable_database_factory,
):
    dsn = disposable_database_factory("13aretention")
    upgrade_database(dsn, target_revision="20260906_w02_exercise_performance")
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "INSERT INTO withings_daily(date,weight_kg) VALUES ('2026-09-01',80)"
        )
        conn.execute(
            'INSERT INTO "ImportLog"(last_file_processed_at) VALUES (%s)', (START,)
        )
        conn.execute(
            "INSERT INTO wger_exercise(id,uuid,name) VALUES (615,%s,'Retained')",
            (uuid4(),),
        )
        conn.execute(
            "INSERT INTO wger_logs(date,exercise_id,set_number,reps) VALUES ('2026-09-01',615,1,5)"
        )
        tables = (
            "withings_daily",
            '"ImportLog"',
            "wger_logs",
            "exercise_performance_metadata",
        )
        before = {t: conn.execute(f"SELECT * FROM {t}").fetchall() for t in tables}
    upgrade_database(dsn)
    assert inspect_database(dsn).compatible
    assert upgrade_database(dsn).pending_revisions == ()
    with psycopg.connect(dsn) as conn:
        assert {
            t: conn.execute(f"SELECT * FROM {t}").fetchall() for t in tables
        } == before
        assert conn.execute("SELECT count(*) FROM provider_connections").fetchone() == (
            0,
        )
        assert conn.execute(
            "SELECT count(*) FROM provider_source_checkpoints"
        ).fetchone() == (0,)


def test_registry_lifetime_constraints_and_wrong_owner_selection(runtime):
    a = activate(runtime, binding(runtime.a))
    assert runtime.repository.register(a) == a
    runtime.repository.disconnect(a)
    with pytest.raises(ConnectionUnavailable):
        runtime.repository.select("withings", profile_id=runtime.b, connection_id=a.id)
    with pytest.raises(psycopg.errors.UniqueViolation):
        runtime.repository.register(
            binding(runtime.b, legacy=False, account=a.account_id)
        )
    with pytest.raises(ConnectionUnavailable, match="rebinding"):
        runtime.repository.register(replace(a, account_id="different"))
    for statement in (
        "UPDATE provider_connections SET profile_id=%s WHERE id=%s",
        "UPDATE provider_connections SET timezone_name=%s WHERE id=%s",
        "UPDATE provider_connections SET legacy_default=%s WHERE id=%s",
    ):
        value = (
            runtime.b
            if "profile_id" in statement
            else "UTC"
            if "timezone_name" in statement
            else False
        )
        with pytest.raises(
            psycopg.errors.RaiseException
        ), runtime.pool.connection() as conn:
            conn.execute(statement, (value, a.id))
    with pytest.raises(
        psycopg.errors.RaiseException
    ), runtime.pool.connection() as conn:
        conn.execute("DELETE FROM provider_connections WHERE id=%s", (a.id,))
    with pytest.raises(
        psycopg.errors.ForeignKeyViolation
    ), runtime.pool.connection() as conn:
        conn.execute("DELETE FROM user_profiles WHERE id=%s", (runtime.a,))


def test_configured_transition_is_explicit_idempotent_and_not_default_driven(
    runtime, monkeypatch, tmp_path
):
    from pete_e.infrastructure import withings_client
    from pete_e.config import settings

    candidate = tmp_path / "oauth.json"
    candidate.write_text(json.dumps(tokens("123")), encoding="utf-8")
    monkeypatch.setattr(
        withings_client, "configured_withings_token_file", lambda: candidate
    )
    monkeypatch.setattr(settings, "WITHINGS_CLIENT_ID", "app")
    monkeypatch.setattr(settings, "WITHINGS_CLIENT_SECRET", "test-client-secret")
    kwargs = dict(
        principal=PRINCIPAL,
        provider="withings",
        profile_id=runtime.a,
        timezone_name="UTC",
        legacy_default=True,
    )
    with pytest.raises(ConnectionUnavailable):
        runtime.service.client("withings")
    a = runtime.service.bind_configured(**kwargs)
    runtime.service.rotate(
        principal=PRINCIPAL, binding=a, credentials=tokens("123", "rotated")
    )
    assert runtime.service.bind_configured(**kwargs) == a
    assert runtime.credentials.read(a)["refresh_token"].endswith("rotated")
    with runtime.pool.connection() as conn:
        conn.execute(
            "UPDATE user_profiles SET is_default=false, timezone='Asia/Tokyo' WHERE id=%s",
            (runtime.a,),
        )
        conn.execute(
            "UPDATE user_profiles SET is_default=true WHERE id=%s", (runtime.b,)
        )
    client = runtime.service.client("withings")
    assert client.binding.id == a.id
    assert client.binding.profile_id == runtime.a
    assert str(client._timezone) == "UTC"
    with runtime.pool.connection() as conn:
        conn.execute(
            "UPDATE user_profiles SET is_active=false WHERE id=%s", (runtime.a,)
        )
    with pytest.raises(ConnectionUnavailable, match="inactive"):
        client.ensure_fresh_token()
    with pytest.raises(ConnectionUnavailable, match="inactive"):
        runtime.service.client("withings")


def test_overlapping_withings_sources_rotation_failures_and_reconnect(
    runtime, monkeypatch
):
    a = activate(runtime, binding(runtime.a))
    b = activate(runtime, binding(runtime.b, legacy=False))
    ca = runtime.service.client("withings", profile_id=runtime.a)
    cb = runtime.service.client("withings", profile_id=runtime.b)
    monkeypatch.setattr(
        WithingsClient,
        "get_summary",
        lambda self, days_back: {
            "date": "2026-09-01",
            "weight": 71 if self.binding.id == a.id else 92,
        },
    )

    class NoDefault:
        def resolve_profile(self, **kwargs):
            raise AssertionError("default must not be resolved")

    for client in (ca, cb):
        service = DailySyncService(
            repository=PostgresDal(runtime.pool),
            withings_source=client,
            apple_ingestor=None,
            wger_ingestor=None,
            profile_service=NoDefault(),
        )
        assert service._sync_withings(
            days=1, profile=service._resolve_health_profile()
        ).success
        assert service._sync_withings(
            days=1, profile=service._resolve_health_profile()
        ).success
    with runtime.pool.connection() as conn:
        assert conn.execute(
            "SELECT profile_id,weight_kg FROM withings_daily ORDER BY profile_id"
        ).fetchall() == [(runtime.a, 71), (runtime.b, 92)]
    runtime.service.rotate(
        principal=PRINCIPAL, binding=a, credentials=tokens(a.account_id, "rotated")
    )
    ca.ensure_fresh_token()
    assert ca.refresh_token.endswith("rotated")
    assert cb.refresh_token.endswith("initial")
    runtime.repository.disconnect(a)
    with pytest.raises(ConnectionUnavailable, match="disconnected"):
        ca.ensure_fresh_token()
    with pytest.raises(ConnectionUnavailable):
        runtime.service.rotate(
            principal=PRINCIPAL, binding=a, credentials=tokens(b.account_id)
        )
    cb.ensure_fresh_token()
    runtime.service.rotate(
        principal=PRINCIPAL, binding=a, credentials=tokens(a.account_id, "reconnected")
    )
    ca.ensure_fresh_token()
    assert ca.binding.identity() == a.identity()
    assert ca.refresh_token.endswith("reconnected")


def test_withings_refresh_reload_identity_and_persistence_failure_never_fallback(
    runtime, monkeypatch
):
    a = activate(runtime, binding(runtime.a), tokens(runtime.a, expires=1))
    b = activate(runtime, binding(runtime.b, legacy=False))
    ca = runtime.service.client("withings", profile_id=runtime.a)
    cb = runtime.service.client("withings", profile_id=runtime.b)
    calls = []

    def refresh(url, *, data, timeout):
        calls.append(data["refresh_token"])
        return SimpleNamespace(
            status_code=200,
            json=lambda: {
                "status": 0,
                "body": {**tokens(a.account_id, "provider"), "expires_in": 3600},
            },
        )

    monkeypatch.setattr("pete_e.infrastructure.withings_client.requests.post", refresh)
    ca.ensure_fresh_token()
    assert calls == [f"refresh-{runtime.a}-initial"]
    assert runtime.credentials.read(a)["refresh_token"].endswith("provider")
    # A live client reloads storage; removal cannot use cached or environment tokens.
    (runtime.credentials.root / f"{a.id}.json").unlink()
    with pytest.raises(ConnectionUnavailable):
        ca.ensure_fresh_token()
    cb.ensure_fresh_token()
    assert calls == [f"refresh-{runtime.a}-initial"]
    runtime.credentials.write(a, tokens(a.account_id, expires=1))
    original_write = runtime.credentials.write
    monkeypatch.setattr(
        runtime.credentials,
        "write",
        lambda *args: (_ for _ in ()).throw(OSError("secret payload")),
    )
    with pytest.raises(ConnectionUnavailable) as error:
        ca.ensure_fresh_token()
    assert "secret payload" not in str(error.value)
    monkeypatch.setattr(runtime.credentials, "write", original_write)
    monkeypatch.setattr(
        "pete_e.infrastructure.withings_client.requests.post",
        lambda *args, **kwargs: SimpleNamespace(
            status_code=200, json=lambda: {"status": 0, "body": tokens(b.account_id)}
        ),
    )
    with pytest.raises(ConnectionUnavailable, match="identity mismatch"):
        ca.ensure_fresh_token()
    assert runtime.credentials.read(a)["userid"] == a.account_id
    assert runtime.credentials.read(b)["userid"] == b.account_id


def test_apple_checkpoints_overlap_retry_and_reconnect_without_legacy_adoption(
    runtime, monkeypatch
):
    monkeypatch.setattr(runtime.service, "_validate_credentials", lambda *args: None)
    a = activate(runtime, binding(runtime.a, "dropbox"), {"refresh_token": "a"})
    b = activate(
        runtime, binding(runtime.b, "dropbox", legacy=False), {"refresh_token": "b"}
    )
    later = datetime(2026, 9, 3, tzinfo=timezone.utc)
    with runtime.pool.connection() as conn:
        conn.execute(
            'INSERT INTO "ImportLog"(last_file_processed_at) VALUES (%s)',
            (datetime(2030, 1, 1, tzinfo=timezone.utc),),
        )
        wa = AppleHealthWriter(conn, profile_id=runtime.a, connection_id=a.id)
        wb = AppleHealthWriter(conn, profile_id=runtime.b, connection_id=b.id)
        assert wa.get_last_import_timestamp() == wb.get_last_import_timestamp() == START
        wa.save_last_import_timestamp(later)
        wa.save_last_import_timestamp(START)
        assert wa.get_last_import_timestamp() == later
        assert wb.get_last_import_timestamp() == START
    with pytest.raises(RuntimeError), runtime.pool.connection() as conn:
        AppleHealthWriter(
            conn, profile_id=runtime.b, connection_id=b.id
        ).save_last_import_timestamp(later)
        raise RuntimeError("failed file write/checkpoint transaction")
    with runtime.pool.connection() as conn:
        assert (
            AppleHealthWriter(
                conn, profile_id=runtime.b, connection_id=b.id
            ).get_last_import_timestamp()
            == START
        )
        with pytest.raises(ValueError, match="owner mismatch"):
            AppleHealthWriter(conn, profile_id=runtime.b, connection_id=a.id)
    # Lost source state must not restart at the legacy epoch or adopt ImportLog.
    with pytest.raises(ValueError, match="checkpoint is missing"):
        with runtime.pool.connection() as conn:
            conn.execute(
                "DELETE FROM provider_source_checkpoints WHERE connection_id=%s",
                (a.id,),
            )
            AppleHealthWriter(
                conn, profile_id=runtime.a, connection_id=a.id
            ).get_last_import_timestamp()
    runtime.repository.disconnect(a)
    runtime.service.rotate(
        principal=PRINCIPAL, binding=a, credentials={"refresh_token": "new-a"}
    )
    with runtime.pool.connection() as conn:
        assert (
            AppleHealthWriter(
                conn, profile_id=runtime.a, connection_id=a.id
            ).get_last_import_timestamp()
            == later
        )
        assert (
            AppleHealthWriter(
                conn, profile_id=runtime.b, connection_id=b.id
            ).get_last_import_timestamp()
            == START
        )


def test_wger_selection_is_installation_account_scoped_and_second_execution_stays_gated(
    runtime,
):
    a = binding(runtime.a, "wger")
    creds = dict(
        api_key="test-a",
        account_id=a.account_id,
        installation_id=str(a.installation_id),
        server_url=a.server_url,
    )
    a = activate(runtime, a, creds)
    b = replace(
        binding(runtime.b, "wger", legacy=False), installation_id=a.installation_id
    )
    b = activate(runtime, b, {**creds, "account_id": b.account_id, "api_key": "test-b"})
    client = runtime.service.client("wger", profile_id=runtime.a)
    assert client._headers()["Authorization"] == "Token test-a"
    assert client._timezone_name == a.timezone_name
    runtime.service.rotate(
        principal=PRINCIPAL,
        binding=a,
        credentials={**creds, "api_key": "test-a-rotated"},
    )
    assert client._headers()["Authorization"] == "Token test-a-rotated"
    with pytest.raises(ConnectionUnavailable, match="Additional Wger"):
        runtime.service.client("wger", profile_id=runtime.b)
    with runtime.pool.connection() as conn:
        conn.execute(
            "UPDATE user_profiles SET is_default=false, is_active=false WHERE id=%s",
            (runtime.a,),
        )
        conn.execute(
            "UPDATE user_profiles SET is_default=true WHERE id=%s", (runtime.b,)
        )
    with pytest.raises(ConnectionUnavailable, match="inactive"):
        runtime.service.client("wger")
    with pytest.raises(ConnectionUnavailable, match="Additional Wger"):
        runtime.service.client("wger", profile_id=runtime.b)
    runtime.repository.disconnect(a)
    with pytest.raises(ConnectionUnavailable, match="disconnected"):
        runtime.service.client("wger")
    with pytest.raises(ConnectionUnavailable, match="Additional Wger"):
        runtime.service.client("wger", connection_id=b.id)
    with pytest.raises(ConnectionUnavailable):
        runtime.service.client("wger", profile_id=runtime.b, connection_id=a.id)
    with pytest.raises(ConnectionUnavailable):
        runtime.service.rotate(
            principal=PRINCIPAL,
            binding=a,
            credentials={**creds, "account_id": b.account_id},
        )


def test_lifecycle_waits_for_source_operation_while_other_source_proceeds(runtime):
    a = activate(runtime, binding(runtime.a))
    b = activate(runtime, binding(runtime.b, legacy=False))
    held, release, disconnect_started, disconnected = Event(), Event(), Event(), Event()

    def ingest():
        with runtime.repository.lease(a):
            held.set()
            assert release.wait(10)

    def disconnect():
        disconnect_started.set()
        runtime.repository.disconnect(a)
        disconnected.set()

    with ThreadPoolExecutor(max_workers=2) as workers:
        work = workers.submit(ingest)
        assert held.wait(5)
        stop = workers.submit(disconnect)
        assert disconnect_started.wait(5)
        with runtime.repository.lease(b):
            assert not disconnected.is_set()
        release.set()
        work.result(timeout=10)
        stop.result(timeout=10)
    assert disconnected.is_set()
    with pytest.raises(ConnectionUnavailable, match="disconnected"):
        with runtime.repository.lease(a):
            pytest.fail("disconnected source ran")


def test_actual_apple_ingest_overlaps_profiles_and_replays_only_failed_source(
    runtime, monkeypatch
):
    from pete_e.infrastructure.apple_health_ingestor import AppleHealthDropboxIngestor
    from pete_e.infrastructure.connection_credentials import ConnectionAccess
    from tests.test_apple_checkpointing import _Client, _valid_export

    monkeypatch.setattr(runtime.service, "_validate_credentials", lambda *args: None)
    sources = [
        activate(
            runtime,
            binding(profile, "dropbox", legacy=profile == runtime.a),
            {"refresh_token": str(profile)},
        )
        for profile in (runtime.a, runtime.b)
    ]
    changed = datetime(2026, 9, 2, tzinfo=timezone.utc)
    path = "/metrics/HealthAutoExport-same.json"
    ingestors = []
    for index, source in enumerate(sources):
        client = _Client(
            [(changed, path)],
            {
                path: _valid_export(
                    point_date="2026-09-01 08:00:00 +0100", value=100 + index
                )
            },
        )
        client._connection_access = ConnectionAccess(
            source, runtime.repository, runtime.credentials
        )
        ingestors.append(
            AppleHealthDropboxIngestor(
                dal=PostgresDal(runtime.pool),
                client=client,
                profile_service=SimpleNamespace(
                    resolve_profile=lambda **kw: pytest.fail("resolved default")
                ),
            )
        )
    ingestors[0]._client.download_failures[path] = 1
    assert not ingestors[0].ingest().success
    assert ingestors[1].ingest().success
    with runtime.pool.connection() as conn:
        assert conn.execute(
            'SELECT profile_id,value FROM "DailyMetric"'
        ).fetchall() == [(runtime.b, 101)]
    assert ingestors[0].get_last_import_timestamp() == START
    assert ingestors[1].get_last_import_timestamp() == changed
    with runtime.pool.connection() as conn:
        conn.execute(
            "UPDATE user_profiles SET is_default=false WHERE id=%s", (runtime.a,)
        )
        conn.execute(
            "UPDATE user_profiles SET is_default=true WHERE id=%s", (runtime.b,)
        )
    assert ingestors[0].ingest().success
    assert ingestors[0].ingest().success
    assert ingestors[1].ingest().success
    with runtime.pool.connection() as conn:
        assert conn.execute(
            'SELECT profile_id,value FROM "DailyMetric" ORDER BY profile_id'
        ).fetchall() == [(runtime.a, 100), (runtime.b, 101)]
    # Caller-supplied owner cannot redirect a bound source.
    from pete_e.domain.profile import UserProfile

    assert (
        not ingestors[0]
        .ingest(resolved_profile=UserProfile(runtime.b, "b", "B"))
        .success
    )


def test_dropbox_transition_rotation_and_folder_rebinding_fail_closed(
    runtime, monkeypatch
):
    from pete_e.config import settings

    monkeypatch.setattr(settings, "DROPBOX_APP_KEY", "app")
    monkeypatch.setattr(settings, "DROPBOX_APP_SECRET", "test-secret")
    monkeypatch.setattr(settings, "DROPBOX_REFRESH_TOKEN", "test-token")
    monkeypatch.setattr(
        runtime.service, "_dropbox_identity", lambda _: ("dbid:a", "ns:a")
    )
    folder_ids = ["id:h", "id:w"]
    monkeypatch.setattr(
        runtime.service, "_dropbox_folders", lambda *args: tuple(folder_ids)
    )
    kwargs = dict(
        principal=PRINCIPAL,
        provider="dropbox",
        profile_id=runtime.a,
        timezone_name="Europe/London",
        start_after=START,
        legacy_default=True,
    )
    a = runtime.service.bind_configured(**kwargs)
    assert runtime.service.bind_configured(**kwargs) == a
    runtime.repository.disconnect(a)
    original_identity = a.identity()
    folder_ids[0] = "id:replacement"
    with pytest.raises(ConnectionUnavailable, match="folder identity"):
        runtime.service.rotate(
            principal=PRINCIPAL, binding=a, credentials={"refresh_token": "candidate"}
        )
    with pytest.raises(ConnectionUnavailable, match="rebinding"):
        runtime.service.bind_configured(**kwargs)
    assert not runtime.repository.select("dropbox", connection_id=a.id).connected
    folder_ids[0] = "id:h"
    runtime.service.rotate(
        principal=PRINCIPAL,
        binding=a,
        credentials={"refresh_token": "same-account-new-token"},
    )
    assert (
        runtime.repository.select("dropbox", connection_id=a.id).identity()
        == original_identity
    )


def test_simultaneous_refreshes_reload_rotated_token_under_database_lock(
    runtime, monkeypatch
):
    a = activate(runtime, binding(runtime.a), tokens(runtime.a, expires=1))
    clients = [runtime.service.client("withings") for _ in range(2)]
    calls = []

    def refresh(url, *, data, timeout):
        calls.append(data["refresh_token"])
        return SimpleNamespace(
            status_code=200,
            json=lambda: {
                "status": 0,
                "body": {**tokens(a.account_id, "rotated"), "expires_in": 3600},
            },
        )

    monkeypatch.setattr("pete_e.infrastructure.withings_client.requests.post", refresh)
    with ThreadPoolExecutor(max_workers=2) as workers:
        tasks = [workers.submit(client.ensure_fresh_token) for client in clients]
        for task in tasks:
            task.result(timeout=10)
    assert calls == [f"refresh-{a.account_id}-initial"]
    assert all(client.refresh_token.endswith("rotated") for client in clients)


def test_source_timezone_controls_both_withings_and_wger_dst_windows(
    runtime, monkeypatch
):
    from pete_e.infrastructure import withings_client

    a = activate(runtime, binding(runtime.a))
    client = runtime.service.client("withings")

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 3, 29, 12, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(withings_client, "datetime", Clock)
    windows = []
    monkeypatch.setattr(
        client,
        "_fetch_measures",
        lambda start, end: windows.append((start, end)) or {"status": 0, "body": {}},
    )
    assert client.get_summary(days_back=0)["date"] == "2026-03-29"
    assert int(windows[0][1].timestamp() - windows[0][0].timestamp()) == 23 * 3600
    w = binding(runtime.a, "wger")
    activate(
        runtime,
        w,
        dict(
            api_key="test",
            account_id=w.account_id,
            installation_id=str(w.installation_id),
            server_url=w.server_url,
        ),
    )
    wc = runtime.service.client("wger")
    captured = []
    monkeypatch.setattr(
        wc, "get_all_pages", lambda path, params: captured.append(params) or []
    )
    from datetime import date

    wc.get_workout_logs(date(2026, 3, 29), date(2026, 3, 29))
    start = datetime.fromisoformat(captured[0]["date__gte"])
    end = datetime.fromisoformat(captured[0]["date__lt"])
    assert (end - start).total_seconds() == 23 * 3600
    assert runtime.repository.select("withings").id == a.id


def test_database_rejects_invalid_shapes_and_checkpoint_for_wrong_provider(runtime):
    a = activate(runtime, binding(runtime.a))
    with pytest.raises(
        psycopg.errors.ForeignKeyViolation
    ), runtime.pool.connection() as conn:
        conn.execute(
            "INSERT INTO provider_source_checkpoints(connection_id,last_file_processed_at) VALUES (%s,%s)",
            (a.id, START),
        )
    with pytest.raises(
        psycopg.errors.CheckViolation
    ), runtime.pool.connection() as conn:
        conn.execute(
            "INSERT INTO provider_connections(id,profile_id,provider,account_id,timezone_name) VALUES (%s,%s,'wger','other','UTC')",
            (uuid4(), runtime.b),
        )
    with pytest.raises(psycopg.errors.UniqueViolation):
        runtime.repository.register(binding(runtime.b))
    dropbox_a = runtime.repository.register(binding(runtime.a, "dropbox"))
    with pytest.raises(psycopg.errors.UniqueViolation):
        runtime.repository.register(
            replace(
                binding(runtime.b, "dropbox", legacy=False),
                namespace_id=dropbox_a.namespace_id,
            )
        )


def test_failed_initial_credential_write_retains_unconnected_reservation_for_retry(
    runtime, monkeypatch
):
    a = runtime.repository.register(binding(runtime.a))
    write = runtime.credentials.write
    monkeypatch.setattr(
        runtime.credentials,
        "write",
        lambda *args: (_ for _ in ()).throw(ConnectionUnavailable("write failed")),
    )
    with pytest.raises(ConnectionUnavailable):
        runtime.service.rotate(
            principal=PRINCIPAL, binding=a, credentials=tokens(a.account_id)
        )
    assert not runtime.repository.select("withings").connected
    with pytest.raises(ConnectionUnavailable, match="disconnected"):
        runtime.service.client("withings")
    monkeypatch.setattr(runtime.credentials, "write", write)
    runtime.service.rotate(
        principal=PRINCIPAL, binding=a, credentials=tokens(a.account_id)
    )
    assert runtime.service.client("withings").binding.id == a.id
