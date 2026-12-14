"""J06B operator path on guarded DB, with intercepted HTTPS and fake proof."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from pete_e.application import profile_workouts
from pete_e.cli import jefit_operations as console
from pete_e.domain.provider_connection import ConnectionUnavailable
from pete_e.infrastructure import jefit_operations as ops
from pete_e.infrastructure.postgres_dal import PostgresDal
from pete_e.infrastructure.schema_migrations import upgrade_database
from tests.integration import test_jefit_readiness as lab
from tests.integration.test_workout_switch import stage

runtime = lab.runtime
REAL_EXCHANGE = ops.jefit_https._exchange
pytestmark = pytest.mark.integration


@pytest.fixture
def prepared(runtime, monkeypatch):
    s = lab.Setup(runtime)
    monkeypatch.setattr(ops, "STORE", runtime.credentials.root)
    monkeypatch.setattr(ops, "verify_token", s.api.verify)
    monkeypatch.setattr(ops.jefit_https, "_exchange", s.send)
    s.api = ops.JefitOperations(runtime.pool)
    s.bind()
    s.decision = ops.ReadDecision(
        runtime.a,
        s.source.id,
        s.proof.version,
        lab.ZONE,
        lab.DAY,
        lab.DAY,
        2,
        10,
        600,
        s.proof.expires_at,
    )
    return s


def grant(s):
    s.grant = s.api.authorize_reads(s.owner, s.decision)
    s.params["grant_id"] = s.grant


def report(s):
    profile = SimpleNamespace(id=s.run.a, timezone=lab.ZONE, is_active=True)
    return (
        profile_workouts.ProfileWorkoutReader(
            PostgresDal(s.run.pool), profile, lab.DAY, lab.DAY + timedelta(days=1)
        )
        .completed()
        .report()
    )


def test_shadow_limits_replay_stop(prepared):
    s = prepared
    for change in (
        dict(version=uuid4()),
        dict(zone="UTC"),
        dict(cap=0),
        dict(expires_at=s.proof.expires_at + timedelta(seconds=60)),
    ):
        with pytest.raises(ConnectionUnavailable):
            s.api.authorize_reads(s.owner, replace(s.decision, **change))
    grant(s)
    with pytest.raises(ConnectionUnavailable):
        grant(s)
    for shift in (1, -1):
        invalid = lab.DAY + timedelta(days=shift)
        with pytest.raises(ConnectionUnavailable):
            s.capture(start=invalid, end=invalid)
    s.send.assert_not_called()
    first = s.capture()
    assert first.coverage == "partial" and s.capture(request_id=first.revision) == first
    assert (
        s.send.call_args.args[0]
        == "/api/v2/user/sessions?startDate=1790809200&endDate=1790895600"
    )
    assert s.send.call_args.args[1] == {"Authorization": "Bearer synthetic"}
    _, _, meta, trees = s.api.inspect_capture(s.owner, first.revision)
    assert meta[1] == "partial" and len(trees) == 1
    assert report(s)["workout_count"] is None
    with pytest.raises(ConnectionUnavailable):
        s.review(first)
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(lambda _: s.capture().coverage, range(2))) == [
            "partial",
            "unavailable",
        ]
    assert s.send.call_count == 2
    with s.run.pool.connection() as conn:
        assert conn.execute("SELECT count(*) FROM jefit_trial_attempts").fetchone() == (
            2,
        )
        assert not conn.execute("SELECT 1 FROM workout_source_fences").fetchone()
    s.api.stop(s.owner, s.run.a, s.source.id)
    with pytest.raises(ConnectionUnavailable):
        s.capture()
    assert s.send.call_count == 2


def test_owner_review_real_reader_closed_calendar(prepared, monkeypatch):
    s = prepared
    grant(s)
    stage(s.run)
    with pytest.raises(ConnectionUnavailable):
        s.capture()
    s.switch()
    first = s.capture()
    monkeypatch.setattr(
        profile_workouts, "date_in_zone", lambda _: lab.DAY + timedelta(days=1)
    )
    assert report(s)["workout_count"] is None
    _, _, meta, _ = s.api.inspect_capture(s.owner, first.revision)
    answers = iter(
        [
            str(first.revision),
            "ACCOUNT AND READ ONLY SCOPE VERIFIED",
            "CURRENT SAVED TREES VERIFIED",
            "FRESH COMPLETE WINDOW VERIFIED",
            "INDIVIDUAL POUNDS VERIFIED",
            (s.proof.expires_at - timedelta(seconds=30)).isoformat(),
            "APPROVE PERFORMED WORK",
        ]
    )
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    monkeypatch.setattr(console, "getpass", Mock(side_effect=[meta[0], "310/810"]))
    console.run("approve", s.api, s.owner)
    result = report(s)
    assert result["workout_count"] == 1 and result["cutoff"] == lab.DAY.isoformat()
    s.api.revoke(s.owner, first.revision)
    assert report(s)["workout_count"] is None
    assert s.send.call_count == 1


@pytest.mark.parametrize("runtime", ["20261218_j06a_readiness"], indirect=True)
def test_old_grants_stay_inert(runtime):
    s = lab.Setup(runtime)
    s.bind()
    with runtime.pool.connection() as conn:
        conn.execute(
            "UPDATE provider_connections SET connected=true WHERE id=%s", (s.source.id,)
        )
        conn.execute(
            """INSERT INTO jefit_read_grants
            (id,version,connection_id,profile_id,approved_by,expires_at,per_minute,max_days,fresh_seconds)
            VALUES(%s,%s,%s,%s,%s,clock_timestamp()+interval '1 hour',10,2,600)""",
            (s.grant, s.proof.version, s.source.id, runtime.a, str(s.owner.user.id)),
        )
    upgrade_database(runtime.dsn)
    with pytest.raises(ConnectionUnavailable):
        s.capture()
    s.send.assert_not_called()


def test_unsettled_attempt_blocks_history_and_replay(prepared, monkeypatch):
    s = prepared
    grant(s)
    stage(s.run)
    s.switch()
    first = s.capture()
    _, _, meta, _ = s.api.inspect_capture(s.owner, first.revision)
    review = lab.approval(s.source, s.window, first.revision)
    s.api.approve(
        s.owner,
        review,
        digest=meta[0],
        expires_at=s.proof.expires_at - timedelta(seconds=30),
    )
    monkeypatch.setattr(
        profile_workouts, "date_in_zone", lambda _: lab.DAY + timedelta(days=1)
    )
    assert report(s)["workout_count"] == 1
    original = s.proof

    def lost(*args, **kwargs):
        s.proof = replace(original, elite=False)
        raise TimeoutError

    s.send.side_effect = lost
    key = uuid4()
    with pytest.raises(ConnectionUnavailable):
        s.capture(request_id=key)
    s.proof = original
    assert s.api.status(s.owner, s.run.a, s.source.id) == (2, 1, 1, False)
    assert report(s)["workout_count"] is None
    with pytest.raises(ConnectionUnavailable):
        s.capture(request_id=key)
    assert s.send.call_count == 2


def test_settled_throttle_without_import_blocks_account_after_restart(
    prepared, monkeypatch
):
    from pete_e.infrastructure.jefit_evidence_repository import (
        PostgresJefitEvidenceRepository,
    )
    from tests.infrastructure.test_jefit_reader import page

    s = prepared
    grant(s)
    key = uuid4()
    # Backoff expires immediately, with ample rolling and grant budget left.
    s.send.return_value = page(status=429, headers={"Retry-After": "0"})
    with monkeypatch.context() as failed:
        failed.setattr(
            PostgresJefitEvidenceRepository,
            "_record",
            Mock(side_effect=RuntimeError("interrupted")),
        )
        with pytest.raises(RuntimeError, match="interrupted"):
            s.capture(request_id=key)
    s.api = ops.JefitOperations(s.run.pool)
    assert s.api.status(s.owner, s.run.a, s.source.id) == (1, 0, 1, False)
    with pytest.raises(ConnectionUnavailable):
        s.capture(request_id=key)
    assert "limit" in s.capture().omissions
    s.api.stop(s.owner, s.run.a, s.source.id)
    s.proof = replace(s.proof, version=uuid4())
    s.fields["version"] = s.proof.version
    s.bind()
    s.decision = replace(s.decision, version=s.proof.version)
    grant(s)
    assert "limit" in s.capture().omissions
    assert s.api.status(s.owner, s.run.a, s.source.id) == (1, 0, 1, False)
    assert s.send.call_count == 1


def test_committed_throttle_allows_fresh_command_after_backoff(prepared):
    from tests.infrastructure.test_jefit_reader import page

    s = prepared
    grant(s)
    s.send.side_effect = [
        page(status=429, headers={"Retry-After": "0"}),
        lab.data(lab.workout()),
    ]
    result = s.capture()
    assert "limit" in result.omissions
    assert s.api.status(s.owner, s.run.a, s.source.id) == (1, 0, 0, False)
    s.api = ops.JefitOperations(s.run.pool)
    assert s.capture(request_id=result.revision) == result
    assert s.capture().coverage == "partial"
    assert s.send.call_count == 2


def test_revocation_during_handshake_blocks_write_and_new_key(prepared, monkeypatch):
    from unittest.mock import MagicMock

    s = prepared
    grant(s)
    proof = s.proof
    connection = MagicMock()

    def revoke():
        s.proof = replace(proof, elite=False)

    connection.connect.side_effect = revoke
    monkeypatch.setattr(
        ops.jefit_https, "HTTPSConnection", Mock(return_value=connection)
    )
    monkeypatch.setattr(ops.jefit_https, "_exchange", REAL_EXCHANGE)
    with pytest.raises(ConnectionUnavailable):
        s.capture()
    connection.connect.assert_called_once()
    connection.request.assert_not_called()
    s.proof = proof
    s.api = ops.JefitOperations(s.run.pool)
    assert s.api.status(s.owner, s.run.a, s.source.id) == (1, 1, 1, False)
    assert "limit" in s.capture().omissions
    connection.connect.assert_called_once()
