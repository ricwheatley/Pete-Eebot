"""Guarded disposable DB and intercepted HTTPS. No operator data."""

from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

import pytest

from pete_e.application import profile_workouts
from pete_e.domain.provider_connection import ConnectionUnavailable
from pete_e.infrastructure import (
    command_target_repository,
    jefit_operations,
    jefit_readiness,
)
from pete_e.infrastructure.postgres_dal import PostgresDal
from tests.integration import test_jefit_operations as ops
from tests.integration.test_workout_switch import stage

runtime = ops.runtime
prepared = ops.prepared
lab = ops.lab
pytestmark = pytest.mark.integration


@pytest.fixture
def daily(prepared, monkeypatch):
    s = prepared
    s.today = lab.DAY + timedelta(days=1)
    for module in (
        profile_workouts,
        command_target_repository,
        jefit_operations,
        jefit_readiness,
    ):
        monkeypatch.setattr(module, "date_in_zone", lambda zone, now=None: s.today)
    s.decision = replace(
        s.decision, last=lab.DAY + timedelta(days=10), overlap_days=7, cap=4
    )
    s.read = lambda: s.api.daily(s.run.a, s.grant)
    return s


def test_closed_shadow_and_manual_separation(daily):
    s = daily
    for overlap in (None, 0, 367, True):
        with pytest.raises(ConnectionUnavailable):
            s.api.authorize_reads(s.owner, replace(s.decision, overlap_days=overlap))
    ops.grant(s)
    with pytest.raises(ConnectionUnavailable):
        s.capture()
    with pytest.raises(ConnectionUnavailable):
        s.api.daily(s.run.b, s.grant)
    first = s.read()
    assert s.read() == first and s.send.call_count == 1
    assert ops.report(s)["workout_count"] is None
    stage(s.run)
    s.switch()
    assert ops.report(s)["workout_count"] is None
    s.today += timedelta(days=1)
    s.read()
    assert ops.report(s)["workout_count"] == 1
    s.api.stop(s.owner, s.run.a, s.source.id)
    with pytest.raises(ConnectionUnavailable):
        s.read()
    assert ops.report(s)["workout_count"] is None
    assert s.send.call_count == 2


def test_rolling_snapshot_correction_disappearance_and_rollback(daily):
    s = daily
    ops.grant(s)
    stage(s.run)
    with pytest.raises(ConnectionUnavailable):
        s.read()
    s.send.assert_not_called()
    s.switch()
    first = s.read()
    assert s.read() == first
    report = ops.report(s)
    assert report["coverage"] == "partial" and report["rep_count"] == 8
    assert "30.00 kg" in report["summary"]
    with pytest.raises(ConnectionUnavailable):
        s.review(first)
    s.today += timedelta(days=1)
    s.send.return_value = lab.data(lab.workout(1))
    assert "revision_uncertain" in s.read().omissions
    assert ops.report(s)["rep_count"] == 9
    profile = SimpleNamespace(id=s.run.a, timezone=lab.ZONE, is_active=True)
    reader = profile_workouts.ProfileWorkoutReader(
        PostgresDal(s.run.pool), profile, lab.DAY, s.today
    )
    assert reader.completed().evidence is None
    assert reader.daily()[0]["observed_reps"] == 9
    s.today += timedelta(days=1)
    s.send.return_value = lab.data()
    assert "missing_session" in s.read().omissions
    assert reader.daily() == []
    s.today += timedelta(days=1)
    s.send.return_value = lab.data(lab.workout(1))
    s.read()
    assert ops.report(s)["rep_count"] == 9
    stage(s.run, rollback=True)
    assert reader.daily() == []
    with pytest.raises(ConnectionUnavailable):
        s.read()
    assert s.send.call_count == 4


@pytest.mark.parametrize("runtime", ["20261219_j06b_limits"], indirect=True)
def test_upgrade_preserves_manual_grant_without_daily_enrollment(runtime):
    from pete_e.infrastructure.schema_migrations import upgrade_database

    s = lab.Setup(runtime)
    s.bind()
    s.activate()
    upgrade_database(runtime.dsn)
    assert not upgrade_database(runtime.dsn).pending_revisions
    with runtime.pool.connection() as conn:
        assert not conn.execute("SELECT FROM jefit_daily_policies").fetchall()
    with pytest.raises(ConnectionUnavailable):
        jefit_operations.JefitOperations(runtime.pool).daily(runtime.a, s.grant)
    assert s.capture().coverage == "partial"
    assert s.send.call_count == 1


def test_daily_cap_and_end_are_hard_limits(daily):
    s = daily
    s.decision = replace(s.decision, cap=1, last=lab.DAY + timedelta(days=1))
    ops.grant(s)
    assert s.read().coverage == "partial"
    s.today += timedelta(days=1)
    assert s.read().coverage == "unavailable"
    s.today += timedelta(days=1)
    with pytest.raises(ConnectionUnavailable):
        s.read()
    assert s.send.call_count == 1
