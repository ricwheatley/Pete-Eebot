"""Guarded PostgreSQL and offline JEFIT identity probes."""

from concurrent.futures import ThreadPoolExecutor, TimeoutError
from threading import Event
from uuid import uuid4

import psycopg
import pytest

from pete_e.application.exceptions import NotFoundError
from pete_e.application.provider_connections import ProviderConnectionService
from pete_e.domain.command_target import target_scope
from pete_e.domain.provider_connection import ConnectionUnavailable
from pete_e.infrastructure.schema_migrations import upgrade_database, inspect_database
from tests.infrastructure.test_jefit_connection import probe, reply
from tests.integration import test_provider_connections_integration as sources
from tests.integration.test_profile_commands_integration import target, user

runtime = sources.runtime
ADMIN = sources.PRINCIPAL
pytestmark = pytest.mark.integration


def service(runtime, hook=None):
    owners = {"first": 701, "new": 701, "second": 702}

    def send(request, *, allow_redirects):
        token = request.headers["Authorization"].split()[1]
        if hook:
            hook(token)
        return reply(owners[token])

    return ProviderConnectionService(
        runtime.repository,
        runtime.credentials,
        jefit_probe=probe(send, lambda pat: (str(owners[pat]), "read-only")),
    )


def bind(api, profile, owner="701", pat="first"):
    return api.bind_jefit(
        principal=ADMIN,
        profile_id=profile,
        account_id=owner,
        timezone_name="UTC",
        pat=pat,
    )


def test_no_unverified_registration_or_global_fallback(runtime):
    with pytest.raises(ConnectionUnavailable):
        bind(runtime.service, runtime.a)
    api = service(runtime)
    with pytest.raises(ConnectionUnavailable):
        bind(api, runtime.a, pat="second")
    with pytest.raises(ConnectionUnavailable):
        runtime.repository.select("jefit", profile_id=runtime.a)
    source = bind(api, runtime.a)
    with pytest.raises(ConnectionUnavailable):
        api.client("jefit")
    with pytest.raises(ConnectionUnavailable):
        runtime.service.client("jefit", profile_id=runtime.a)
    with pytest.raises(ConnectionUnavailable):
        api.ingest(principal=ADMIN, provider="jefit", connection_id=source.id)
    with pytest.raises(ConnectionUnavailable):
        bind(api, runtime.b)
    with pytest.raises(ConnectionUnavailable):
        api.client("jefit", profile_id=runtime.b, connection_id=source.id)
    with pytest.raises(ConnectionUnavailable):
        api.rotate(principal=ADMIN, binding=source, credentials={"pat": "second"})
    assert runtime.credentials.read(source) == {"pat": "first"}


def test_empty_rotation_revoked_token_and_swapped_files(runtime):
    api = service(runtime)
    a = bind(api, runtime.a)
    b = bind(api, runtime.b, "702", "second")
    client = api.client("jefit", profile_id=runtime.a)
    api.jefit_probe = probe(lambda *args, **kwargs: reply())
    with pytest.raises(ConnectionUnavailable):
        api.rotate(principal=ADMIN, binding=a, credentials={"pat": "new"})
    assert runtime.credentials.read(a) == {"pat": "first"}
    api.jefit_probe = probe(lambda *args, **kwargs: reply(701, status=401))
    with pytest.raises(ConnectionUnavailable):
        api.client("jefit", profile_id=runtime.a).verify_identity()
    root = runtime.credentials.root
    (root / f"{a.id}.json").write_bytes((root / f"{b.id}.json").read_bytes())
    with pytest.raises(ConnectionUnavailable):
        client.verify_identity()
    assert (
        service(runtime).client("jefit", profile_id=runtime.b).verify_identity()
        == "702"
    )


def test_retained_owner_default_switch_rotation_and_assignment_revocation(runtime):
    seen = []
    api = service(runtime, seen.append)
    actor = user(runtime, runtime.a)
    old = target(runtime, profile=runtime.a, principal=actor)
    a = bind(api, runtime.a)
    b = bind(api, runtime.b, "702", "second")
    frozen = target(runtime, profile=runtime.a, principal=actor)
    with target_scope(old), pytest.raises(ConnectionUnavailable):
        api.client("jefit")
    with target_scope(frozen):
        client = api.client("jefit")
        with pytest.raises(ConnectionUnavailable):
            api.client("jefit", connection_id=b.id)
    with pytest.raises(ConnectionUnavailable):
        client.verify_identity()
    with runtime.pool.connection() as conn:
        conn.execute("UPDATE user_profiles SET is_default=false")
        conn.execute(
            "UPDATE user_profiles SET is_default=true WHERE id=%s", (runtime.b,)
        )
    api.rotate(principal=ADMIN, binding=a, credentials={"pat": "new"})
    with target_scope(frozen):
        assert client.verify_identity() == "701"
        assert seen[-1] == "new"
    assert api.client("jefit", profile_id=runtime.b).verify_identity() == "702"
    with runtime.pool.connection() as conn:
        conn.execute(
            "DELETE FROM auth_user_profiles WHERE user_id=%s", (actor.user.id,)
        )
    with target_scope(frozen), pytest.raises(NotFoundError):
        client.verify_identity()
    assert seen[-1] == "second"


def test_lease_blocks_disconnect_without_blocking_other_owner(runtime):
    entered, release = Event(), Event()

    def hold(pat):
        if pat == "first":
            entered.set()
            assert release.wait(10)

    api = service(runtime)
    a = bind(api, runtime.a)
    bind(api, runtime.b, "702", "second")
    client = service(runtime, hold).client("jefit", profile_id=runtime.a)
    with ThreadPoolExecutor(2) as workers:
        reading = workers.submit(client.verify_identity)
        assert entered.wait(5)
        try:
            stop = workers.submit(api.disconnect, principal=ADMIN, binding=a)
            with pytest.raises(TimeoutError):
                stop.result(timeout=0.2)
            assert api.client("jefit", profile_id=runtime.b).verify_identity() == "702"
        finally:
            release.set()
        assert reading.result() == "701"
        stop.result()
    with pytest.raises(ConnectionUnavailable):
        client.verify_identity()
    with pytest.raises(ConnectionUnavailable):
        bind(api, runtime.b)
    with runtime.pool.connection() as conn:
        conn.execute(
            "UPDATE user_profiles SET is_active=false, is_default=false WHERE id=%s",
            (runtime.a,),
        )
    with pytest.raises(ConnectionUnavailable):
        api.rotate(principal=ADMIN, binding=a, credentials={"pat": "new"})


def test_upgrade_preserves_registry_history_and_ledger(disposable_database_factory):
    dsn = disposable_database_factory("j02")
    upgrade_database(dsn, target_revision="20261213_w05_rest")
    with psycopg.connect(dsn) as conn:
        owner = conn.execute(
            "INSERT INTO user_profiles(slug,display_name,timezone) VALUES ('older','Older','UTC') RETURNING id"
        ).fetchone()[0]
        conn.execute(
            """INSERT INTO provider_connections(id,profile_id,provider,account_id,timezone_name,installation_id,server_url,legacy_default,connected)
         VALUES (%s,%s,'wger','701','UTC',%s,'https://wger.invalid/api/v2',true,true)""",
            (uuid4(), owner, uuid4()),
        )
        conn.execute(
            "INSERT INTO wger_exercise(id,uuid,name) VALUES (615,%s,'Retained')",
            (uuid4(),),
        )
        conn.execute(
            "INSERT INTO wger_logs(date,exercise_id,set_number,reps) VALUES ('2026-09-01',615,1,5)"
        )
        before = conn.execute(
            "SELECT revision,checksum FROM petee_schema_migrations ORDER BY position"
        ).fetchall()
        registry = conn.execute("SELECT * FROM provider_connections").fetchall()
        history = conn.execute("SELECT * FROM wger_logs").fetchall()
    upgrade_database(dsn)
    assert inspect_database(dsn).compatible
    with psycopg.connect(dsn) as conn:
        assert (
            conn.execute(
                "SELECT revision,checksum FROM petee_schema_migrations ORDER BY position"
            ).fetchall()[: len(before)]
            == before
        )
        assert conn.execute("SELECT * FROM provider_connections").fetchall() == registry
        assert conn.execute("SELECT * FROM wger_logs").fetchall() == history
        for account, legacy in [("0701", False), ("701", True)]:
            with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
                conn.execute(
                    """INSERT INTO provider_connections(id,profile_id,provider,account_id,timezone_name,legacy_default)
                VALUES (%s,%s,'jefit',%s,'UTC',%s)""",
                    (uuid4(), owner, account, legacy),
                )
