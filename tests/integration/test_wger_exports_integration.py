"""Real PostgreSQL export proof with synthetic Wger serialization/readback only."""

from copy import deepcopy
from contextlib import nullcontext
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date
from types import SimpleNamespace
from threading import Event
from uuid import UUID

import psycopg
import pytest

from pete_e.application.services import WgerExportService
from pete_e.application.wger_export_state import (
    WgerExportCoordinator,
    ExportOutcomeUnknown,
    ExportVerificationFailed,
)
from pete_e.domain.provider_connection import ConnectionUnavailable
from pete_e.infrastructure.postgres_dal import PostgresDal
from pete_e.infrastructure.schema_migrations import upgrade_database, inspect_database
from pete_e.infrastructure.wger_client import WgerClient
from pete_e.infrastructure.wger_export_repository import PostgresWgerExportRepository
from tests.integration import test_provider_connections_integration as connection_tests
from tests.integration.test_provider_connections_integration import (
    binding,
    activate,
    PRINCIPAL,
)

from tests.wger_export_support import WgerServer, CATALOG_UUID

runtime = connection_tests.runtime

pytestmark = pytest.mark.integration
START = date(2026, 9, 7)
PAYLOAD = {
    "plan_id": 1,
    "week_number": 1,
    "days": [
        {
            "day_of_week": 1,
            "exercises": [
                {
                    "exercise": 615,
                    "sets": 3,
                    "reps": 5,
                    "target_weight_kg": 32.5,
                    "rir": 2,
                    "rest_seconds": 150,
                }
            ],
        }
    ],
}


def configured(runtime, profile, *, legacy=True, server=None, installation=None):
    with runtime.pool.connection() as conn:
        conn.execute(
            "INSERT INTO wger_exercise (id,uuid,name) VALUES (615,%s,'Synthetic catalog') ON CONFLICT (id) DO UPDATE SET uuid=EXCLUDED.uuid",
            (UUID(CATALOG_UUID),),
        )
    from pete_e.infrastructure.equipment_repository import update_inventory

    update_inventory(
        runtime.pool,
        principal=PRINCIPAL,
        profile_id=profile,
        expected_revision=0,
        inventory={
            CATALOG_UUID: {
                "kind": "bar",
                "empty": 20,
                "symmetric": True,
                "plates": [{"kg": 1.25, "quantity": 12}],
            }
        },
    )
    source = binding(profile, "wger", legacy=legacy)
    source = replace(
        source,
        server_url=server or source.server_url,
        installation_id=installation or source.installation_id,
    )
    credentials = dict(
        account_id=source.account_id,
        installation_id=str(source.installation_id),
        server_url=source.server_url,
        api_key="synthetic-key",
    )
    return activate(runtime, source, credentials)


def plan(runtime, profile):
    with runtime.pool.connection() as conn:
        return conn.execute(
            "INSERT INTO training_plans (start_date,weeks,is_active,profile_id) VALUES (%s,1,false,%s) RETURNING id",
            (START, profile),
        ).fetchone()[0]


def engine(runtime, source, server):
    # The state machine/DB contract is exercised for both sources offline. Actual
    # operational client factories and public service still reject the second slot.
    # Replace only the lease/credential access port for the disabled second source.
    # Actual factories and the public service remain covered by separate gate cases.
    client = WgerClient(
        connection_access=SimpleNamespace(binding=source, lease=nullcontext),
        credentials={"api_key": "synthetic-key"},
    )
    assert client._url("/exercise/615/") == source.server_url + "/exercise/615/"
    client._request_once = server.send
    repo = PostgresWgerExportRepository(runtime.pool)
    repo.source(source)
    service = WgerExportService(
        PostgresDal(runtime.pool), client, validation_service=SimpleNamespace()
    )
    return WgerExportCoordinator(repo, client, service)


def submit(engine, plan_id, *, key=None, payload=None):
    return engine.submit(
        plan_id=plan_id,
        week_number=1,
        start=START,
        payload=deepcopy(payload or PAYLOAD),
        request_key=key,
    )


def test_retained_history_empty_upgrade_and_no_adoption(disposable_database_factory):
    dsn = disposable_database_factory("13bretention")
    upgrade_database(dsn, target_revision="20260907_profile_provider_connections")
    with psycopg.connect(dsn) as conn:
        pid = conn.execute(
            "INSERT INTO training_plans(start_date,weeks,is_active) VALUES (%s,1,false) RETURNING id",
            (START,),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO wger_export_log(plan_id,week_number,payload_json,checksum,routine_id) VALUES (%s,1,'{}','retained',999)",
            (pid,),
        )
        before = conn.execute("SELECT * FROM wger_export_log").fetchall()
    upgrade_database(dsn)
    assert inspect_database(dsn).compatible
    assert upgrade_database(dsn).pending_revisions == ()
    with psycopg.connect(dsn) as conn:
        assert conn.execute("SELECT * FROM wger_export_log").fetchall() == before
        assert conn.execute(
            "SELECT profile_id FROM training_plans WHERE id=%s", (pid,)
        ).fetchone() == (None,)
        for table in (
            "wger_export_sources",
            "wger_export_intents",
            "wger_export_operations",
            "wger_export_objects",
            "wger_export_weeks",
        ):
            assert conn.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)


@pytest.mark.parametrize("same_installation", [True, False])
def test_overlapping_profiles_resources_and_equal_payload_replacement(
    runtime, same_installation
):
    a = configured(runtime, runtime.a)
    b = configured(
        runtime,
        runtime.b,
        legacy=False,
        server=a.server_url if same_installation else "https://second.example/api/v2",
        installation=a.installation_id if same_installation else None,
    )
    sa = WgerServer()
    sb = sa if same_installation else WgerServer()
    ea, eb = engine(runtime, a, sa), engine(runtime, b, sb)
    pa, pb = plan(runtime, runtime.a), plan(runtime, runtime.b)
    ra, rb = submit(ea, pa, key="same-key"), submit(eb, pb, key="same-key")
    assert (ra["routine_id"] != rb["routine_id"]) == same_installation
    # Public/name collision exists but must never be looked up or deleted.
    sa.objects["routine", 999] = {
        "id": 999,
        "name": "Pete-E Week 2026-09-07",
        "start": str(START),
        "is_public": True,
    }
    replaced = submit(ea, pa, key="replacement")
    assert replaced["routine_id"] != ra["routine_id"]
    assert ("routine", ra["routine_id"]) not in sa.objects
    assert ("routine", rb["routine_id"]) in sb.objects
    assert ("routine", 999) in sa.objects
    assert ea.repository.current(a, START)["routine_id"] == replaced["routine_id"]
    before = sa.writes()
    assert submit(ea, pa, key="replacement") == replaced
    assert submit(ea, pa)["routine_id"] == replaced["routine_id"]
    assert sa.writes() == before
    assert eb.repository.current(b, START)["routine_id"] == rb["routine_id"]
    with pytest.raises(ConnectionUnavailable, match="superseded"):
        submit(ea, pa, key="same-key")


@pytest.mark.parametrize("resource", ["routine", "day", "sets-config"])
@pytest.mark.parametrize("lost_response", [False, True])
def test_unknown_posts_never_replay_and_known_staging_can_abort(
    runtime, resource, lost_response
):
    source = configured(runtime, runtime.a)
    remote = WgerServer()
    export = engine(runtime, source, remote)
    pid = plan(runtime, runtime.a)
    setattr(
        remote, "fail_after" if lost_response else "fail_before", ("POST", resource)
    )
    with pytest.raises(ExportOutcomeUnknown):
        submit(export, pid, key="retry")
    pending = export.pending(pid, 1, START)
    writes = remote.writes()
    with pytest.raises(ExportOutcomeUnknown):
        export.execute(pending)
    assert remote.writes() == writes
    if resource == "routine":
        with pytest.raises(ExportOutcomeUnknown, match="unknown root"):
            export.abort_staging(pending)
    else:
        staging = export.repository.routine(source, pending["id"])
        export.abort_staging(pending)
        assert ("routine", staging) not in remote.objects
        assert export.pending(pid, 1, START) is None
        assert submit(export, pid, key="new")["routine_id"] != staging


@pytest.mark.parametrize(
    "phase",
    ["prepare", "acknowledge", "verify", "phase", "publish", "cleanup", "complete"],
)
def test_ledger_and_remote_phase_failures_resume_without_duplicate_creates(
    runtime, monkeypatch, phase
):
    source = configured(runtime, runtime.a)
    remote = WgerServer()
    export = engine(runtime, source, remote)
    pid = plan(runtime, runtime.a)
    old = submit(export, pid, key="old")
    repo = export.repository
    if phase == "cleanup":
        remote.fail_after = ("DELETE", "routine")
    elif phase == "verify":
        remote.fail_before = ("GET", "sets-config")
        export.client.max_retries = 1
    else:
        method = "phase" if phase == "complete" else phase
        original = getattr(repo, method)

        def fail(*args, **kwargs):
            if phase == "complete" and args[1] != "complete":
                return original(*args, **kwargs)
            raise OSError("Synthetic ledger unavailable")

        monkeypatch.setattr(repo, method, fail)
    with pytest.raises(Exception):
        submit(export, pid, key="next")
    pending = export.pending(pid, 1, START)
    writes = remote.writes()
    monkeypatch.undo()
    if phase == "acknowledge":
        with pytest.raises(ExportOutcomeUnknown):
            export.execute(pending)
        assert remote.writes() == writes
        assert ("routine", old["routine_id"]) in remote.objects
    else:
        result = export.execute(pending)
        assert result["routine_id"] != old["routine_id"]
        assert ("routine", old["routine_id"]) not in remote.objects
        assert (
            len([c for c in remote.writes() if c[0] == "POST" and c[1] == "routine"])
            == 2
        )
        assert repo.current(source, START)["routine_id"] == result["routine_id"]


def test_verification_mismatch_preserves_old_and_stale_current_is_repaired(runtime):
    source = configured(runtime, runtime.a)
    remote = WgerServer()
    export = engine(runtime, source, remote)
    pid = plan(runtime, runtime.a)
    old = submit(export, pid, key="old")
    remote.alter_read = (
        lambda kind, row: {**row, "value": "999"} if kind == "sets-config" else row
    )
    with pytest.raises(ExportVerificationFailed):
        submit(export, pid, key="next")
    assert ("routine", old["routine_id"]) in remote.objects
    remote.alter_read = None
    result = export.execute(export.pending(pid, 1, START))
    del remote.objects["routine", result["routine_id"]]
    repaired = submit(export, pid)
    assert repaired["routine_id"] != result["routine_id"]
    assert (
        export.repository.current(source, START)["routine_id"] == repaired["routine_id"]
    )


def test_plan_connection_constraints_wrong_owner_and_immutable_retry_identity(runtime):
    a = configured(runtime, runtime.a)
    b = configured(runtime, runtime.b, legacy=False, installation=a.installation_id)
    export = engine(runtime, a, WgerServer())
    pa, pb = plan(runtime, runtime.a), plan(runtime, runtime.b)
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        submit(export, pb, key="wrong-owner")
    result = submit(export, pa, key="key")
    with pytest.raises(ConnectionUnavailable, match="conflicts"):
        submit(export, pa, key="key", payload={"days": []})
    for sql, args in [
        (
            "UPDATE wger_export_sources SET account_id=%s WHERE connection_id=%s",
            ("wrong", a.id),
        ),
        (
            "UPDATE wger_export_intents SET connection_id=%s WHERE id=%s",
            (b.id, UUID(result["intent_id"])),
        ),
        ("UPDATE training_plans SET profile_id=%s WHERE id=%s", (runtime.b, pa)),
        ("DELETE FROM wger_export_objects WHERE connection_id=%s", (a.id,)),
        (
            "UPDATE wger_export_operations SET response='{}' WHERE intent_id=%s",
            (UUID(result["intent_id"]),),
        ),
    ]:
        with pytest.raises(psycopg.Error), runtime.pool.connection() as conn:
            conn.execute(sql, args)


def test_real_service_selection_defaults_lifecycle_rotation_null_and_secondary_gates(
    runtime,
):
    a = configured(runtime, runtime.a)
    b = configured(runtime, runtime.b, legacy=False, installation=a.installation_id)
    pa, pb, pnull = (
        plan(runtime, runtime.a),
        plan(runtime, runtime.b),
        plan(runtime, None),
    )
    remote = WgerServer()
    selected = []
    observed_credentials = []

    def factory(**kwargs):
        selected.append(kwargs)
        client = runtime.service.client("wger", **kwargs)

        def transport(method, path, **kwargs):
            observed_credentials.append(client._headers()["Authorization"])
            return remote.send(method, path, **kwargs)

        client._request_once = transport
        return client

    dal = PostgresDal(runtime.pool)
    service = WgerExportService(
        dal, client_factory=factory, validation_service=SimpleNamespace()
    )
    # Stored payload conversion is independent of selection; keep real plan owner queries.
    service._assemble_payload = lambda **kw: deepcopy(PAYLOAD)
    service._annotate_and_enrich_payload = lambda **kw: 0
    dal.get_plan_week_rows = lambda *args: [{"week_number": 1}]
    first = service.replace_stored_plan_week(
        plan_id=pa, week_number=1, start_date=START
    )
    assert selected == [{"profile_id": runtime.a}]
    with runtime.pool.connection() as conn:
        conn.execute("UPDATE user_profiles SET is_default=false")
        conn.execute(
            "UPDATE user_profiles SET is_default=true WHERE id=%s", (runtime.b,)
        )
    assert (
        service.replace_stored_plan_week(plan_id=pa, week_number=1, start_date=START)[
            "routine_id"
        ]
        == first["routine_id"]
    )
    credentials = runtime.credentials.read(a)
    runtime.service.rotate(
        principal=PRINCIPAL,
        binding=a,
        credentials={**credentials, "api_key": "rotated"},
    )
    assert (
        service.replace_stored_plan_week(plan_id=pa, week_number=1, start_date=START)[
            "routine_id"
        ]
        == first["routine_id"]
    )
    assert observed_credentials[-1] == "Token rotated"
    before = remote.writes()
    runtime.repository.disconnect(a)
    for pid in (pa, pb, pnull):
        with pytest.raises(ConnectionUnavailable):
            service.replace_stored_plan_week(
                plan_id=pid, week_number=1, start_date=START
            )
    runtime.service.rotate(principal=PRINCIPAL, binding=a, credentials=credentials)
    with runtime.pool.connection() as conn:
        conn.execute(
            "UPDATE user_profiles SET is_active=false WHERE id=%s", (runtime.a,)
        )
    for pid in (pa, pb):
        with pytest.raises(ConnectionUnavailable):
            service.replace_stored_plan_week(
                plan_id=pid, week_number=1, start_date=START
            )
    assert remote.writes() == before
    with runtime.pool.connection() as conn:
        conn.execute(
            "UPDATE user_profiles SET is_active=true WHERE id=%s", (runtime.a,)
        )
    assert (
        service.replace_stored_plan_week(plan_id=pa, week_number=1, start_date=START)[
            "routine_id"
        ]
        == first["routine_id"]
    )
    wrong = WgerExportService(
        dal,
        wger_client=SimpleNamespace(binding=b),
        validation_service=SimpleNamespace(),
    )
    with pytest.raises(ConnectionUnavailable, match="owner"):
        wrong.replace_stored_plan_week(plan_id=pa, week_number=1, start_date=START)


@pytest.mark.parametrize("lost", [False, True])
def test_promotion_failure_reads_before_retry_and_preserves_both_routines(
    runtime, lost
):
    source = configured(runtime, runtime.a)
    remote = WgerServer()
    export = engine(runtime, source, remote)
    pid = plan(runtime, runtime.a)
    old = submit(export, pid, key="old")
    setattr(remote, "fail_after" if lost else "fail_before", ("PATCH", "routine"))
    with pytest.raises(ExportOutcomeUnknown):
        submit(export, pid, key="next")
    pending = export.pending(pid, 1, START)
    assert pending["phase"] == "verified"
    assert ("routine", old["routine_id"]) in remote.objects
    writes = remote.writes()
    new = export.execute(pending)
    after = remote.writes()[len(writes) :]
    assert not any(c[0] == "POST" for c in after)
    assert sum(c[0] == "PATCH" for c in after) == (0 if lost else 1)
    assert export.repository.current(source, START)["routine_id"] == new["routine_id"]


@pytest.mark.parametrize("method", ["prepare", "acknowledge", "phase", "publish"])
def test_database_commit_response_loss_recovers_recorded_outcome(
    runtime, monkeypatch, method
):
    source = configured(runtime, runtime.a)
    remote = WgerServer()
    export = engine(runtime, source, remote)
    pid = plan(runtime, runtime.a)
    repo = export.repository
    original = getattr(repo, method)

    def lost(*args, **kwargs):
        original(*args, **kwargs)
        raise OSError("Synthetic lost DB commit response")

    monkeypatch.setattr(repo, method, lost)
    with pytest.raises(
        ConnectionUnavailable if method in ("prepare", "acknowledge") else OSError
    ):
        submit(export, pid, key="retry")
    pending = export.pending(pid, 1, START)
    before = remote.writes()
    monkeypatch.undo()
    if method == "prepare":
        with pytest.raises(ExportOutcomeUnknown):
            export.execute(pending)
        assert remote.writes() == before == []
    else:
        result = export.execute(pending)
        assert result["routine_id"] == 1
        assert sum(c[0] == "POST" and c[1] == "routine" for c in remote.writes()) == 1


def test_published_retry_does_not_delete_old_when_new_disappears(runtime):
    source = configured(runtime, runtime.a)
    remote = WgerServer()
    export = engine(runtime, source, remote)
    pid = plan(runtime, runtime.a)
    old = submit(export, pid, key="old")
    remote.fail_before = ("DELETE", "routine")
    with pytest.raises(ExportOutcomeUnknown):
        submit(export, pid, key="new")
    pending = export.pending(pid, 1, START)
    new_id = export.repository.current(source, START)["routine_id"]
    del remote.objects["routine", new_id]
    before = remote.writes()
    with pytest.raises(ExportVerificationFailed):
        export.execute(pending)
    assert remote.writes() == before
    assert ("routine", old["routine_id"]) in remote.objects


def test_retry_isolation_custom_resource_types_and_database_pointer_constraints(
    runtime,
):
    a = configured(runtime, runtime.a)
    b = configured(runtime, runtime.b, legacy=False, installation=a.installation_id)
    remote = WgerServer()
    ea, eb = engine(runtime, a, remote), engine(runtime, b, remote)
    pa, pb = plan(runtime, runtime.a), plan(runtime, runtime.b)
    remote.fail_after = ("POST", "day")
    with pytest.raises(ExportOutcomeUnknown):
        submit(ea, pa, key="shared-key")
    rb = submit(eb, pb, key="shared-key")
    pending = ea.pending(pa, 1, START)
    before = remote.writes()
    with pytest.raises(ExportOutcomeUnknown):
        ea.execute(pending)
    assert remote.writes() == before
    ea.abort_staging(pending)
    assert ("routine", rb["routine_id"]) in remote.objects
    ra = submit(ea, pa, key="after-abort")
    for query, args in [
        (
            "UPDATE wger_export_weeks SET routine_id=%s WHERE connection_id=%s",
            (rb["routine_id"], a.id),
        ),
        (
            "UPDATE wger_export_weeks SET intent_id=%s WHERE connection_id=%s",
            (UUID(rb["intent_id"]), a.id),
        ),
        (
            "UPDATE wger_export_weeks SET intent_id=%s WHERE connection_id=%s",
            (pending["id"], a.id),
        ),
    ]:
        with pytest.raises(
            psycopg.errors.ForeignKeyViolation
        ), runtime.pool.connection() as conn:
            conn.execute(query, args)
    assert ea.repository.current(a, START)["routine_id"] == ra["routine_id"]


def test_custom_exercise_creates_are_journaled_without_name_adoption(runtime):
    source = configured(runtime, runtime.a)
    remote = WgerServer()
    export = engine(runtime, source, remote)
    pid = plan(runtime, runtime.a)
    payload = {
        "days": [
            {
                "day_of_week": 1,
                "exercises": [
                    {
                        "exercise": None,
                        "exercise_name": "Mobility",
                        "details": {
                            "session_type": "stretch_routine",
                            "display_name": "Mobility",
                        },
                    }
                ],
            }
        ]
    }
    remote.fail_after = ("POST", "exercise-translation")
    with pytest.raises(ExportOutcomeUnknown):
        submit(export, pid, key="stretch", payload=payload)
    pending = export.pending(pid, 1, START)
    before = remote.writes()
    with pytest.raises(ExportOutcomeUnknown):
        export.execute(pending)
    with pytest.raises(ExportOutcomeUnknown, match="catalog"):
        export.abort_staging(pending)
    assert remote.writes() == before
    assert not any(c[0] == "PATCH" for c in before)


def test_catalog_uuid_mismatch_fails_before_any_remote_write_and_is_frozen(runtime):
    source = configured(runtime, runtime.a)
    remote = WgerServer()
    export = engine(runtime, source, remote)
    pid = plan(runtime, runtime.a)
    remote.objects["exercise", 615]["uuid"] = "00000000-0000-4000-8000-000000000999"
    with pytest.raises(ExportVerificationFailed, match="UUID"):
        submit(export, pid, key="catalog")
    assert remote.writes() == []
    pending = export.pending(pid, 1, START)
    assert pending["exercise_uuids"] == {"615": CATALOG_UUID}
    # Retry uses the captured catalog identity, even if local catalog sync changed.
    with runtime.pool.connection() as conn:
        conn.execute(
            "UPDATE wger_exercise SET uuid=%s WHERE id=615",
            (UUID("00000000-0000-4000-8000-000000000999"),),
        )
    with pytest.raises(ExportVerificationFailed, match="UUID"):
        export.execute(pending)
    assert remote.writes() == []
    remote.objects["exercise", 615]["uuid"] = CATALOG_UUID
    assert export.execute(pending)["routine_id"] == 1


def test_foreign_intent_and_duplicate_provider_id_cannot_gain_object_authority(runtime):
    a = configured(runtime, runtime.a)
    b = configured(runtime, runtime.b, legacy=False, installation=a.installation_id)
    remote = WgerServer()
    ea, eb = engine(runtime, a, remote), engine(runtime, b, remote)
    pa, pb = plan(runtime, runtime.a), plan(runtime, runtime.b)
    ra = submit(ea, pa, key="a")
    before = remote.writes()
    intent = ea.repository.get(a, UUID(ra["intent_id"]))
    with pytest.raises(ConnectionUnavailable, match="connection/profile"):
        eb.execute(intent)
    assert remote.writes() == before
    original = eb.client._request_once

    def duplicate(method, path, **kwargs):
        if method == "POST" and path.endswith("/routine/"):
            return {"id": ra["routine_id"], **kwargs["json"]}
        return original(method, path, **kwargs)

    eb.client._request_once = duplicate
    # The bound client sanitizes the DB error; the acknowledged mapping is still
    # absent and the unique installation/resource reservation remains with A.
    with pytest.raises(ConnectionUnavailable):
        submit(eb, pb, key="b")
    assert not eb.repository.owns(b, "routine", ra["routine_id"])
    assert ea.repository.owns(a, "routine", ra["routine_id"])
    pending = eb.pending(pb, 1, START)
    with pytest.raises(ExportOutcomeUnknown):
        eb.execute(pending)


@pytest.mark.parametrize("lifecycle", ["disconnect", "deactivate"])
def test_export_source_lease_serializes_lifecycle_without_blocking_other_source(
    runtime, lifecycle
):
    a = configured(runtime, runtime.a)
    b = configured(runtime, runtime.b, legacy=False, installation=a.installation_id)
    pid = plan(runtime, runtime.a)
    entered, release, changing, changed = Event(), Event(), Event(), Event()
    remote = WgerServer()
    client = runtime.service.client("wger", connection_id=a.id)

    def transport(method, path, **kwargs):
        if method == "POST" and path.endswith("/routine/"):
            entered.set()
            assert release.wait(10)
        return remote.send(method, path, **kwargs)

    client._request_once = transport
    dal = PostgresDal(runtime.pool)
    dal.get_plan_week_rows = lambda *args: [{"week_number": 1}]
    service = WgerExportService(dal, client, validation_service=SimpleNamespace())
    service._assemble_payload = lambda **kw: deepcopy(PAYLOAD)
    service._annotate_and_enrich_payload = lambda **kw: 0

    def change():
        changing.set()
        if lifecycle == "disconnect":
            runtime.repository.disconnect(a)
        else:
            with runtime.pool.connection() as conn:
                conn.execute(
                    "UPDATE user_profiles SET is_active=false WHERE id=%s", (runtime.a,)
                )
        changed.set()

    with ThreadPoolExecutor(max_workers=2) as workers:
        exported = workers.submit(
            service.replace_stored_plan_week,
            plan_id=pid,
            week_number=1,
            start_date=START,
        )
        assert entered.wait(10)
        stopped = workers.submit(change)
        try:
            assert changing.wait(5)
            assert not changed.wait(0.2)
            with runtime.repository.lease(b, execution=False):
                pass
        finally:
            release.set()
        result = exported.result(timeout=10)
        stopped.result(timeout=10)
    assert changed.is_set()
    assert (
        PostgresWgerExportRepository(runtime.pool).current(a, START)["routine_id"]
        == result["routine_id"]
    )
    before = remote.writes()
    with pytest.raises(ConnectionUnavailable):
        service.replace_stored_plan_week(plan_id=pid, week_number=1, start_date=START)
    assert remote.writes() == before


def test_service_retry_uses_frozen_payload_before_readiness_and_credential_loss_fails_closed(
    runtime,
):
    a = configured(runtime, runtime.a)
    pid = plan(runtime, runtime.a)
    remote = WgerServer()
    client = runtime.service.client("wger", connection_id=a.id)
    client._request_once = remote.send
    dal = PostgresDal(runtime.pool)
    dal.get_plan_week_rows = lambda *args: [{"week_number": 1}]
    service = WgerExportService(dal, client, validation_service=SimpleNamespace())
    service._assemble_payload = lambda **kw: deepcopy(PAYLOAD)
    service._annotate_and_enrich_payload = lambda **kw: 0
    remote.fail_after = ("PATCH", "routine")
    with pytest.raises(ExportOutcomeUnknown):
        service.replace_stored_plan_week(
            plan_id=pid, week_number=1, start_date=START, request_key="frozen"
        )

    def forbidden(*args, **kwargs):
        raise AssertionError("retry must not rebuild plan/readiness")

    service._assemble_payload = forbidden
    dal.get_plan_week_rows = forbidden
    result = service.export_plan_week(
        pid, 1, START, force_overwrite=True, request_key="frozen"
    )
    assert result["routine_id"] == 1
    assert (
        service.export_plan_week(
            pid, 1, START, force_overwrite=True, request_key="frozen"
        )
        == result
    )
    # Creating a new client is also part of retry: a missing same-source envelope
    # cannot try global credentials, even if a completed mapping exists.
    (runtime.credentials.root / f"{a.id}.json").unlink()

    def factory(**kw):
        return runtime.service.client("wger", **kw)

    service = WgerExportService(
        dal, client_factory=factory, validation_service=SimpleNamespace()
    )
    before = remote.writes()
    with pytest.raises(ConnectionUnavailable, match="credentials"):
        service.export_plan_week(pid, 1, START, request_key="frozen")
    assert remote.writes() == before


def test_abort_is_idempotent_after_final_ledger_commit_response_loss(
    runtime, monkeypatch
):
    a = configured(runtime, runtime.a)
    pid = plan(runtime, runtime.a)
    remote = WgerServer()
    export = engine(runtime, a, remote)
    remote.fail_after = ("POST", "day")
    with pytest.raises(ExportOutcomeUnknown):
        submit(export, pid, key="abort")
    pending = export.pending(pid, 1, START)
    client = runtime.service.client("wger", connection_id=a.id)
    client._request_once = remote.send
    service = WgerExportService(
        PostgresDal(runtime.pool),
        client,
        export_repository=export.repository,
        validation_service=SimpleNamespace(),
    )
    original = export.repository.phase

    def lost(*args):
        original(*args)
        raise OSError("Synthetic lost abort commit response")

    monkeypatch.setattr(export.repository, "phase", lost)
    target = dict(plan_id=pid, week_number=1, start_date=START, intent_id=pending["id"])
    with pytest.raises(OSError):
        service.abort_staged_export(**target)
    before = remote.writes()
    monkeypatch.undo()
    service.abort_staged_export(**target)
    assert remote.writes() == before
    assert export.repository.get(a, pending["id"])["phase"] == "aborted"
