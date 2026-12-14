"""Synthetic J06A decisions exist only in guarded disposable PostgreSQL."""

from dataclasses import replace
from datetime import date, datetime, timezone, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
import psycopg

from pete_e.application.profile_workouts import ProfileWorkoutReader
from pete_e.application.exceptions import ConflictError
from pete_e.domain.provider_connection import ConnectionUnavailable
from pete_e.domain.workout_evidence import HistoryWindow
from pete_e.infrastructure.jefit_readiness import JefitReadiness, TokenProof
from pete_e.infrastructure.schema_migrations import upgrade_database
from tests.infrastructure.test_jefit_verification import approval, data, page, save
from tests.integration import test_jefit_connection_integration as identity
from tests.integration.test_profile_commands_integration import user
from tests.integration.test_workout_switch import stage

runtime = identity.runtime
pytestmark = pytest.mark.integration
ZONE = "Europe/London"
DAY = date(2026, 10, 1)


def later():
    return datetime.now(timezone.utc) + timedelta(minutes=5)


def workout(version=0):
    row = save(version)
    stamp = int(datetime(2026, 10, 1, 12, tzinfo=timezone.utc).timestamp())
    row.update(date=stamp, edit_time=stamp + version + 1)
    for log in row["logs"]:
        log["date"] = stamp
        for item in log["log_sets"]:
            item["date"] = stamp + item["index"]
    return row


class Setup:
    def __init__(self, runtime):
        self.run = runtime
        self.owner = user(runtime, runtime.a, role="owner")
        self.proof = TokenProof(uuid4(), "701", "read-only", True, later())
        self.send = Mock(return_value=data(workout()))
        self.api = JefitReadiness(
            runtime.pool,
            runtime.credentials.root,
            verify=lambda pat: self.proof if pat == "synthetic" else None,
            transport=self.send,
        )
        self.fields = dict(
            profile_id=runtime.a,
            account="701",
            zone=ZONE,
            version=self.proof.version,
            pat="synthetic",
        )
        self.window = HistoryWindow(runtime.a, ZONE, DAY, DAY)
        self.grant = uuid4()

    def bind(self):
        self.source = self.api.stage(self.owner, **self.fields)
        self.params = dict(
            profile_id=self.run.a,
            connection_id=self.source.id,
            zone=ZONE,
            grant_id=self.grant,
            start=DAY,
            end=DAY,
            per_minute=10,
        )

    def activate(self):
        with self.run.pool.connection() as conn:
            conn.execute(
                "UPDATE provider_connections SET connected=true WHERE id=%s",
                (self.source.id,),
            )
            conn.execute(
                """INSERT INTO jefit_read_grants
               (id,version,connection_id,profile_id,approved_by,expires_at,per_minute,max_days,fresh_seconds)
               VALUES(%s,%s,%s,%s,%s,clock_timestamp()+interval '1 hour',10,2,600)""",
                (
                    self.grant,
                    self.proof.version,
                    self.source.id,
                    self.run.a,
                    str(self.owner.user.id),
                ),
            )

            conn.execute(
                "INSERT INTO jefit_read_limits VALUES (%s,%s,%s,10)",
                (self.grant, DAY - timedelta(days=1), DAY),
            )

    def switch(self):
        with self.run.pool.connection() as conn:
            conn.execute(
                "INSERT INTO jefit_cutover_decisions(grant_id,profile_id,approved_by) VALUES(%s,%s,'synthetic')",
                (self.grant, self.run.a),
            )

    def capture(self, **overrides):
        return self.api.capture(
            self.owner, **{**self.params, "request_id": uuid4(), **overrides}
        )

    def review(self, result, **changes):
        with self.run.pool.connection() as conn:
            digest = conn.execute(
                "SELECT digest FROM jefit_imports WHERE target_id=%s",
                (result.revision,),
            ).fetchone()[0]
        review = approval(self.source, self.window, result.revision)
        self.api.approve(
            self.owner, replace(review, **changes), digest=digest, expires_at=later()
        )

    def report(self):
        profile = SimpleNamespace(id=self.run.a, timezone=ZONE, is_active=True)
        from pete_e.infrastructure.postgres_dal import PostgresDal

        dal = PostgresDal(self.run.pool)
        assert ProfileWorkoutReader(dal, profile, DAY, DAY).completed().evidence is None
        return (
            ProfileWorkoutReader(
                dal, profile, DAY, DAY, approved_history=self.api.history
            )
            .completed()
            .report()
        )


@pytest.fixture
def ready(runtime):
    s = Setup(runtime)
    s.bind()
    s.activate()
    stage(runtime)
    s.switch()
    return s


@pytest.mark.parametrize("runtime", ["20261217_j06t_trial"], indirect=True)
def test_separate_decisions(runtime):
    upgrade_database(runtime.dsn)
    s = Setup(runtime)
    with pytest.raises(ConnectionUnavailable):
        s.api.stage(user(runtime, runtime.a, suffix="two"), **s.fields)
    proof = s.proof
    for change in [
        dict(scope="read-write"),
        dict(elite=False),
        dict(account_id="702"),
        dict(version=uuid4()),
        dict(expires_at=later() - timedelta(days=1)),
    ]:
        s.proof = replace(proof, **change)
        with pytest.raises(ConnectionUnavailable):
            s.bind()
    s.proof = proof
    s.bind()
    assert not s.source.connected
    with pytest.raises(ConnectionUnavailable):
        s.capture()
    s.activate()
    first = s.capture()
    assert not first.completed
    with pytest.raises(ConnectionUnavailable):
        s.review(first)
    stage(runtime)
    with pytest.raises(ConflictError):
        s.capture(request_id=first.revision)
    with pytest.raises(ConnectionUnavailable):
        s.capture()
    s.switch()
    for extra in [
        dict(per_minute=11),
        dict(grant_id=uuid4()),
        dict(connection_id=uuid4()),
        dict(start=DAY - timedelta(days=2)),
    ]:
        with pytest.raises(ConnectionUnavailable):
            s.capture(**extra)
    assert s.send.call_count == 1
    assert s.report()["workout_count"] is None


def test_replay_review_correction_missing(ready):
    s = ready
    first = s.capture()
    assert first.coverage == "partial"
    assert s.capture(request_id=first.revision) == first
    assert s.send.call_count == 1
    assert s.report()["volume_kg_reps"] is None
    for change in [
        dict(individual_pounds_verified=False),
        dict(saved_pairs=frozenset()),
        dict(current_trees_verified=False),
    ]:
        with pytest.raises(ConnectionUnavailable):
            s.review(first, **change)
    s.review(first)
    assert s.report()["set_count"] == 2
    assert s.report()["volume_kg_reps"]
    assert not s.api.history(replace(s.window, profile_id=s.run.b)).evidence
    s.send.return_value = data(workout(1))
    second = s.capture()
    assert "revision_uncertain" in second.omissions
    assert s.report()["set_count"] is None
    s.review(second)
    assert s.report()["workout_count"] == 1
    s.send.return_value = data()
    missing = s.capture()
    assert "missing_session" in missing.omissions
    assert s.report()["set_count"] is None
    with pytest.raises(ConnectionUnavailable):
        s.review(second)
    with s.run.pool.connection() as conn:
        assert conn.execute("SELECT count(*) FROM jefit_sessions").fetchone() == (2,)


@pytest.mark.parametrize("stop", ["revoke", "disconnect", "rollback", "proof", "owner"])
def test_withdraw(ready, stop):
    s = ready
    result = s.capture()
    s.review(result)
    assert s.report()["workout_count"] == 1
    if stop == "revoke":
        s.api.revoke(s.owner, result.revision)
    elif stop == "disconnect":
        s.run.repository.disconnect(s.source)
        with s.run.pool.connection() as conn:
            assert conn.execute("SELECT grant_id FROM jefit_read_stops").fetchone() == (
                s.grant,
            )
    elif stop == "rollback":
        stage(s.run, rollback=True)
    elif stop == "owner":
        with s.run.pool.connection() as conn:
            conn.execute(
                "DELETE FROM auth_user_roles WHERE user_id=%s", (s.owner.user.id,)
            )
    else:
        s.proof = replace(s.proof, scope="read-write")
    assert s.report()["workout_count"] is None
    assert s.send.call_count == 1


@pytest.mark.parametrize("mode", ["lost", "throttle", "server", "stale"])
def test_failure(ready, mode):
    s = ready
    if mode == "lost":
        s.send.side_effect = TimeoutError
    elif mode == "throttle":
        s.send.return_value = page(status=429, headers={"Retry-After": "120"})
    elif mode == "server":
        s.send.return_value = page(status=503)
    else:
        s.send.return_value.headers["Age"] = "100"
    result = s.capture()
    assert result.coverage == ("stale" if mode == "stale" else "unavailable")
    assert s.capture(request_id=result.revision) == result
    if mode in {"lost", "throttle"}:
        assert "limit" in s.capture().omissions
    assert s.send.call_count == 1
    with s.run.pool.connection() as conn, pytest.raises(psycopg.Error):
        conn.execute("DELETE FROM jefit_credentials")


def test_expired_excessive_and_mismatched_review(ready):
    s = ready
    result = s.capture()
    review = approval(s.source, s.window, result.revision)
    with s.run.pool.connection() as conn:
        digest = conn.execute(
            "SELECT digest FROM jefit_imports WHERE target_id=%s", (result.revision,)
        ).fetchone()[0]
    with pytest.raises(ConnectionUnavailable):
        s.api.approve(s.owner, review, digest="0" * 64, expires_at=later())
    for minutes in [-10, 10]:
        with pytest.raises(psycopg.Error):
            s.api.approve(
                s.owner,
                review,
                digest=digest,
                expires_at=later() + timedelta(minutes=minutes),
            )
    assert s.report()["set_count"] is None


def test_rotation_cannot_revive_grant_or_history(ready):
    s = ready
    result = s.capture()
    s.review(result)
    s.run.repository.disconnect(s.source)
    s.proof = replace(s.proof, version=uuid4())
    s.fields["version"] = s.proof.version
    s.bind()
    with s.run.pool.connection() as conn:
        conn.execute(
            "UPDATE provider_connections SET connected=true WHERE id=%s", (s.source.id,)
        )
        assert conn.execute("SELECT count(*) FROM jefit_credentials").fetchone() == (2,)
    with pytest.raises(ConnectionUnavailable):
        s.capture()
    assert s.report()["workout_count"] is None
    assert s.send.call_count == 1


@pytest.mark.parametrize("runtime", ["20261217_j06t_trial"], indirect=True)
def test_retains_trial_ledger_without_creating_grants(runtime):
    from tests.integration.test_jefit_trial_integration import setup_trial, command

    grant = setup_trial(runtime)
    assert command(runtime).run(runtime.actor, grant) == "agreed"

    def snapshot():
        with runtime.pool.connection() as conn:
            return [
                conn.execute(query).fetchall()
                for query in (
                    "SELECT * FROM jefit_trial_attempts ORDER BY ordinal",
                    "SELECT * FROM jefit_trial_results ORDER BY ordinal",
                    "SELECT * FROM jefit_trial_receipts",
                )
            ]

    before = snapshot()
    assert list(map(len, before)) == [3, 3, 1]
    upgrade_database(runtime.dsn)
    assert snapshot() == before
    with runtime.pool.connection() as conn:
        assert not conn.execute("SELECT 1 FROM jefit_read_grants").fetchone()
        assert not conn.execute("SELECT 1 FROM jefit_cutover_decisions").fetchone()


def test_proof_loss_while_reserving(ready, monkeypatch):
    from pete_e.infrastructure.jefit_trial_ledger import TrialLedger

    reserve = TrialLedger.reserve

    def delayed(*args):
        accepted = reserve(*args)
        ready.proof = replace(ready.proof, elite=False)
        return accepted

    monkeypatch.setattr(TrialLedger, "reserve", delayed)
    with pytest.raises(ConnectionUnavailable):
        ready.capture()
    ready.send.assert_not_called()
    with ready.run.pool.connection() as conn:
        assert conn.execute("SELECT count(*) FROM jefit_trial_attempts").fetchone() == (
            1,
        )
        assert not conn.execute("SELECT 1 FROM jefit_trial_results").fetchone()


def test_generic_job_replay_and_tampered_envelope(ready):
    from pete_e.application.profile_commands import run_target

    result = ready.capture()
    ready.review(result)
    target = ready.api.commands.get(str(result.revision))
    service = SimpleNamespace(repository=SimpleNamespace(pool=ready.run.pool))
    with pytest.raises(ValueError, match="dedicated"):
        run_target(target, job_service=service)
    path = ready.api.root / str(ready.proof.version) / f"{ready.source.id}.json"
    assert path.stat().st_mode & 0o777 == 0o600
    path.unlink()
    assert ready.report()["workout_count"] is None
    with pytest.raises(ConnectionUnavailable):
        ready.capture()
    assert ready.send.call_count == 1
