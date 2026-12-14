"""Trial-only reservations, synthetic proof and fake transport on disposable PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import psycopg
import pytest

from pete_e.application.exceptions import ConflictError, NotFoundError
from pete_e.domain.jefit_import import bounds
from pete_e.domain.provider_connection import ProviderConnection, ConnectionUnavailable
from pete_e.infrastructure.jefit_trial import TrialApproval, TrialCommand, OPERATION
from pete_e.infrastructure.schema_migrations import upgrade_database, inspect_database
from tests.infrastructure.test_jefit_trial import terms
from tests.infrastructure.test_jefit_verification import data, save, page
from tests.integration import test_jefit_connection_integration as identity
from tests.integration.test_profile_commands_integration import user
from tests.integration.test_workout_switch import stage

runtime = identity.runtime
pytestmark = pytest.mark.integration


def setup_trial(runtime):
    source = runtime.repository.register(
        ProviderConnection(
            uuid4(), runtime.a, "jefit", "701", "Europe/London", connected=False
        )
    )
    runtime.credentials.write(source, {"pat": "first"})
    grant = replace(terms(), profile_id=runtime.a, connection_id=source.id)
    runtime.actor = user(runtime, runtime.a)
    runtime.source = source
    runtime.calls = []
    runtime.revoked = False
    runtime.grants = {grant.request_id: grant}
    runtime.version = grant.credential_version
    rows = []
    for i, (start, end) in enumerate(grant.windows()[:2]):
        row = save(offset=i)
        stamp = int(bounds(start, end, grant.zone)[0]) + 500
        row.update(date=stamp, edit_time=stamp + 20)
        row["logs"][0]["date"] = stamp
        for item in row["logs"][0]["log_sets"]:
            item["date"] = stamp
        rows.append(row)
    runtime.replies = [data(rows[0]), data(rows[1]), data(*reversed(rows))]
    return grant


def command(runtime):
    def send(request, *, allow_redirects, deadline):
        assert not allow_redirects and request.method == "GET"
        assert request.headers == {"Authorization": "Bearer first"}
        runtime.calls.append(request.url)
        return runtime.replies.pop(0)

    return TrialCommand(
        runtime.repository,
        runtime.credentials,
        verify=lambda key: TrialApproval(
            runtime.grants[key],
            runtime.actor.actor_id,
            "701",
            True,
            True,
            True,
            runtime.revoked,
        ),
        attest=lambda pat, version: ("701", "read-only")
        if pat == "first" and version == runtime.version
        else None,
        compare=lambda target, ordinal, rows: True,
        transport=send,
    )


def fresh(runtime, grant, **changes):
    updated = replace(grant, request_id=uuid4(), **changes)
    runtime.grants[updated.request_id] = updated
    return updated


@pytest.mark.parametrize("runtime", ["20261216_j06_fence"], indirect=True)
def test_trial_legacy_upgrade_replay_and_drain(runtime):
    g = setup_trial(runtime)
    upgrade_database(runtime.dsn)
    assert inspect_database(runtime.dsn).compatible
    with ThreadPoolExecutor(2) as pool:
        assert (
            list(pool.map(lambda _: command(runtime).run(runtime.actor, g), range(2)))
            == ["agreed"] * 2
        )
    assert runtime.calls == [
        f"https://www.jefit.com/api/v2/user/sessions?startDate={int(lo)}&endDate={int(hi)}"
        for lo, hi in (bounds(a, b, g.zone) for a, b in g.windows())
    ]
    with pytest.raises(ConflictError):
        command(runtime).run(runtime.actor, replace(g, per_minute=4))
    assert command(runtime).run(runtime.actor, fresh(runtime, g)) == "limit"
    with runtime.pool.connection() as conn:
        for table in (
            "jefit_imports",
            "jefit_sessions",
            "workout_source_fences",
            "application_jobs",
        ):
            assert not conn.execute(f"SELECT FROM {table}").fetchall()
        assert not conn.execute(
            "SELECT connected FROM provider_connections WHERE id=%s", (g.connection_id,)
        ).fetchone()[0]
        assert conn.execute("SELECT count(*) FROM jefit_trial_attempts").fetchone() == (
            3,
        )
    for table in (
        "jefit_trial_attempts",
        "jefit_trial_results",
        "jefit_trial_receipts",
    ):
        with pytest.raises(psycopg.Error), runtime.pool.connection() as conn:
            conn.execute(f"DELETE FROM {table}")
    stage(runtime)
    with pytest.raises(ConflictError):
        command(runtime).run(runtime.actor, g)
    assert len(runtime.calls) == 3


@pytest.mark.parametrize(
    "status,reason",
    [
        (401, "access"),
        (503, "unexpected"),
        (429, "throttled"),
        (302, "unexpected"),
        (200, "unexpected"),
    ],
)
def test_stop_no_auto_retry(runtime, status, reason):
    g = setup_trial(runtime)
    runtime.replies[0] = (
        page(status=status, headers={"Retry-After": "120"}) if status != 200 else data()
    )
    assert command(runtime).run(runtime.actor, g) == reason
    assert command(runtime).run(runtime.actor, g) == reason
    if status == 429:
        assert command(runtime).run(runtime.actor, fresh(runtime, g)) == "limit"
        with runtime.pool.connection() as conn:
            assert conn.execute(
                "SELECT blocked_until-finished_at > interval '119 seconds' FROM jefit_trial_results"
            ).fetchone()[0]
    assert len(runtime.calls) == 1


def test_lost_response_blocks_account(runtime):
    g = setup_trial(runtime)
    runtime.replies = []
    assert command(runtime).run(runtime.actor, g) == "uncertain"
    assert command(runtime).run(runtime.actor, fresh(runtime, g)) == "limit"
    assert len(runtime.calls) == 1


def test_crash_does_not_refund_or_resume(runtime):
    g = setup_trial(runtime)
    c = command(runtime)

    def crash(*args, **kwargs):
        raise SystemExit

    c.transport = crash
    with pytest.raises(SystemExit):
        c.run(runtime.actor, g)
    assert command(runtime).run(runtime.actor, g) == "uncertain"
    assert command(runtime).run(runtime.actor, fresh(runtime, g)) == "limit"
    assert not runtime.calls


def test_scope_expiry_rotation_and_authority(runtime):
    g = setup_trial(runtime)
    c = command(runtime)
    c.attest = lambda *args: ("701", "write")
    assert c.run(runtime.actor, g) == "denied"
    assert (
        command(runtime).run(
            runtime.actor,
            fresh(
                runtime, g, expires=datetime.now(timezone.utc) - timedelta(seconds=1)
            ),
        )
        == "expired"
    )
    runtime.revoked = True
    assert command(runtime).run(runtime.actor, fresh(runtime, g)) == "denied"
    runtime.revoked = False
    runtime.credentials.write(runtime.source, {"pat": "new"})
    assert command(runtime).run(runtime.actor, fresh(runtime, g)) == "denied"
    with runtime.pool.connection() as conn:
        conn.execute(
            "DELETE FROM auth_user_profiles WHERE user_id=%s", (runtime.actor.user.id,)
        )
    with pytest.raises(NotFoundError):
        command(runtime).run(runtime.actor, g)
    assert not runtime.calls


def test_refuse_existing_operations_and_foreign_source(runtime):
    g = setup_trial(runtime)
    c = command(runtime)
    c.commands.prepare(
        principal=runtime.actor,
        profile_id=g.profile_id,
        target_id=g.request_id,
        operation="jefit_evidence_offline",
        parameters=g.parameters(),
    )
    with pytest.raises(ConflictError):
        c.run(runtime.actor, g)
    with pytest.raises(ConnectionUnavailable):
        c.run(runtime.actor, replace(fresh(runtime, g), connection_id=uuid4()))
    assert OPERATION == "jefit_trial_read" and not runtime.calls


def test_independent_workers_contend_for_last_reservation(runtime):
    g = replace(setup_trial(runtime), per_minute=1)

    def try_claim(_):
        c = command(runtime)
        t = c.commands.prepare(
            principal=runtime.actor,
            operation=OPERATION,
            parameters=g.parameters(),
            profile_id=g.profile_id,
        )
        return c.ledger.reserve(t, runtime.source, 1)

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(try_claim, range(2))) == [False, True]


def test_independent_approval_and_inflight_revocation(runtime):
    g = setup_trial(runtime)
    for change in [
        dict(confirmed_account="702"),
        dict(actor_id="other"),
        dict(elite=False),
        dict(operator_authorized=False),
        dict(trial_only=False),
        dict(terms=g),
    ]:
        c = command(runtime)
        lookup = c.verify
        c.verify = lambda key: replace(lookup(key), **change)
        assert c.run(runtime.actor, fresh(runtime, g)) == "denied"
    assert not runtime.calls
    c = command(runtime)

    def revoke(*args):
        runtime.revoked = True
        return True

    c.compare = revoke
    assert c.run(runtime.actor, g) == "unexpected"
    assert len(runtime.calls) == 1


def test_union_drift(runtime):
    g = setup_trial(runtime)
    runtime.replies[2] = runtime.replies[0]
    assert command(runtime).run(runtime.actor, g) == "disagreed"
    assert len(runtime.calls) == 3


def test_missing_retry_after_blocks_new_grant(runtime):
    g = setup_trial(runtime)
    runtime.replies[0] = page(status=429)
    assert command(runtime).run(runtime.actor, g) == "throttled"
    assert command(runtime).run(runtime.actor, fresh(runtime, g)) == "limit"
    with runtime.pool.connection() as conn:
        assert conn.execute(
            "SELECT NOT isfinite(blocked_until) FROM jefit_trial_results"
        ).fetchone()[0]
    assert len(runtime.calls) == 1


def test_no_generic_retry_or_nested_trial(runtime):
    from types import SimpleNamespace
    from pete_e.application.profile_commands import run_target, PROFILE_OPERATIONS
    from pete_e.domain.command_target import target_scope

    g = setup_trial(runtime)
    c = command(runtime)
    t = c.commands.prepare(
        principal=runtime.actor,
        operation=OPERATION,
        parameters=g.parameters(),
        profile_id=g.profile_id,
        target_id=g.request_id,
    )
    assert OPERATION not in PROFILE_OPERATIONS
    with pytest.raises(ValueError, match="isolated trial"):
        run_target(t, job_service=SimpleNamespace(repository=runtime.repository))
    with target_scope(t), pytest.raises(ConnectionUnavailable):
        c.run(runtime.actor, g)
    assert not runtime.calls


def test_quota_cannot_be_reset_by_higher_limit_or_new_key(runtime):
    g = setup_trial(runtime)
    assert (
        command(runtime).run(runtime.actor, fresh(runtime, g, per_minute=1)) == "limit"
    )
    assert command(runtime).run(runtime.actor, g) == "limit"
    assert len(runtime.calls) == 1


def test_revocation_after_reservation_and_independent_disagreement(runtime):
    g = setup_trial(runtime)
    c = command(runtime)
    verify = c.verify

    def expire(key):
        approval = verify(key)
        runtime.revoked = True
        return approval

    c.verify = expire
    assert c.run(runtime.actor, g) == "denied"
    assert not runtime.calls
    runtime.revoked = False
    c = command(runtime)
    c.compare = lambda *args: False
    assert c.run(runtime.actor, fresh(runtime, g)) == "disagreed"
    assert len(runtime.calls) == 1
