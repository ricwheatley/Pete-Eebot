"""Guarded synthetic command and source integration."""

from concurrent.futures import ThreadPoolExecutor, TimeoutError
from datetime import datetime, timezone
from threading import Event

import pytest

from pete_e.application.composition import (
    provide_offline_jefit_import,
    prepare_offline_jefit_import,
    provide_daily_sync_service,
)
from pete_e.application.profile_commands import local_principal
from pete_e.domain.provider_connection import ConnectionUnavailable
from tests.infrastructure.test_jefit_reader import Harness, page, session
from tests.integration import test_jefit_connection_integration as identity
from tests import test_daily_sync_service as daily

runtime = identity.runtime
pytestmark = pytest.mark.integration


def command(runtime, h, actor=None):
    target = prepare_offline_jefit_import(
        registry=runtime.repository,
        principal=actor or local_principal(),
        profile_id=runtime.a,
        now=datetime(2027, 1, 16, tzinfo=timezone.utc),
        mode="daily",
    )
    assert target.parameters == {"start": "2027-01-10", "end": "2027-01-16"}
    return provide_offline_jefit_import(
        registry=runtime.repository,
        credentials=runtime.credentials,
        reader=h.reader,
        target_id=target.id,
    )


def test_concurrent_replay_edits_move_hidden_cache_and_absence(runtime):
    identity.bind(identity.service(runtime), runtime.a)
    edited = session()
    edited["logs"][0]["log_sets"][1]["reps"] = 9
    moved = session()
    moved["date"] += 86400
    hidden = dict(session(), logs=session()["logs"][:-1], exercise_count=4)
    h = Harness(
        page(status=503),
        page(session()),
        page(edited),
        page(moved),
        page(hidden),
        page(session(), headers={"Age": "45"}),
        page(),
    )
    original = command(runtime, h)
    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = list(pool.map(lambda _: original(profile_id=runtime.a), range(2)))
    assert a == b and len(h.calls) == 2 and not a.completed
    assert "cache_unverified" in a.omissions
    for reason in [
        "revision_uncertain",
        "possible_move",
        "missing_log",
        "cache",
        "missing_session",
    ]:
        receipt = command(runtime, h)(profile_id=runtime.a)
        assert reason in receipt.omissions and not receipt.completed
    assert receipt.coverage == "empty"
    assert original(profile_id=runtime.a) == a and len(h.calls) == 7
    with runtime.pool.connection() as conn:
        assert conn.execute("SELECT count(*) FROM jefit_imports").fetchone() == (6,)
        assert conn.execute("SELECT count(*) FROM jefit_sessions").fetchone() == (5,)
        assert conn.execute(
            "SELECT DISTINCT facts->'reps' FROM jefit_sets WHERE set_id='52' ORDER BY 1"
        ).fetchall() == [(6,), (9,)]
        assert conn.execute(
            "SELECT count(*) FROM jefit_current_observations"
        ).fetchone() == (0,)


def test_access_failure_isolated_and_retained(runtime):
    identity.bind(identity.service(runtime), runtime.a)
    h = Harness(
        page(session(), pages=2, total=2),
        page(status=403, error="entitlement_required"),
    )
    run = command(runtime, h)
    repository = daily._Repository()
    service = provide_daily_sync_service(
        repository=repository,
        withings_source=daily._Withings(),
        apple_ingestor=daily._Apple(),
        wger_ingestor=daily._Wger(),
        profile_service=daily._ProfileService(profile_id=runtime.a),
        offline_jefit_import=run,
    )
    result = service.run_full(days=3)
    assert result.failures == ("JEFIT",)
    assert result.statuses == {
        "Withings": "ok",
        "Apple Health": "ok",
        "Wger": "ok",
        "Database": "ok",
        "JEFIT": "unavailable",
    }
    assert repository.actual_refreshes == 1
    receipt = run(profile_id=runtime.a)
    assert "entitlement_required" in receipt.omissions
    assert receipt.coverage == "unavailable" and len(h.calls) == 2
    with runtime.pool.connection() as conn:
        assert conn.execute("SELECT count(*) FROM jefit_sessions").fetchone() == (0,)


def test_disconnect_waits_then_denies_replay_and_new_reads(runtime):
    api = identity.service(runtime)
    source = identity.bind(api, runtime.a)
    entered, release = Event(), Event()
    h = Harness(page(session()))

    def send(*args, **kwargs):
        entered.set()
        assert release.wait(10)
        return h.send(*args, **kwargs)

    h.reader.transport = send
    run = command(runtime, h)
    other = command(runtime, h)
    with pytest.raises(ConnectionUnavailable):
        run(profile_id=runtime.b)
    with ThreadPoolExecutor(max_workers=2) as pool:
        attempt = pool.submit(run, profile_id=runtime.a)
        assert entered.wait(5)
        disconnect = pool.submit(
            api.disconnect, principal=identity.ADMIN, binding=source
        )
        with pytest.raises(TimeoutError):
            disconnect.result(timeout=0.2)
        release.set()
        assert attempt.result().coverage == "partial"
        disconnect.result()
    for call in (run, other):
        with pytest.raises(ConnectionUnavailable):
            call(profile_id=runtime.a)
    assert len(h.calls) == 1


def test_distinct_targets_serialized_and_assignment_rechecked(runtime):
    from pete_e.application.exceptions import NotFoundError
    from tests.integration.test_profile_commands_integration import user

    identity.bind(identity.service(runtime), runtime.a)
    actor = user(runtime, runtime.a)
    h = Harness(page(session()), page())
    one = command(runtime, h, actor)
    two = command(runtime, h, actor)
    with ThreadPoolExecutor(max_workers=2) as pool:
        receipts = list(pool.map(lambda run: run(profile_id=runtime.a), [one, two]))
    assert len({r.revision for r in receipts}) == 2
    empty = next(r for r in receipts if r.coverage == "empty")
    assert "missing_session" in empty.omissions
    assert [one(profile_id=runtime.a), two(profile_id=runtime.a)] == receipts
    with runtime.pool.connection() as conn:
        conn.execute(
            "DELETE FROM auth_user_profiles WHERE user_id=%s", (actor.user.id,)
        )
    with pytest.raises(NotFoundError):
        one(profile_id=runtime.a)
    assert len(h.calls) == 2
