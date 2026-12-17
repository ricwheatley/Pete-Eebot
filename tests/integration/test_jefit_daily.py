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


def test_activation_routine_health_and_saved_history(daily):
    import json

    s = daily
    ops.grant(s)
    for _ in range(2):
        s.api.activate_daily(s.owner, s.run.a, s.source.id, s.grant, lab.DAY)
    dal = PostgresDal(s.run.pool)
    assert dal.jefit_status(s.run.a)["state"] == "awaiting sync"
    result = s.read()
    assert result.coverage == "partial"
    before = dal.jefit_status(s.run.a)
    assert before["synced"] and before["workout"] and before["updated"]
    assert before["workout"] != before["synced"]
    body = {
        "data": {
            "name": "A",
            "id": "u_1",
            "days": [
                {
                    "id": "u_2",
                    "user_id": int(s.source.account_id),
                    "name": "Rest",
                    "rest_day": True,
                    "day_exercises": [],
                }
            ],
        }
    }
    s.send.return_value = SimpleNamespace(
        status_code=200, content=json.dumps(body).encode(), headers={}
    )
    for _ in range(2):
        assert s.api.daily(s.run.a, s.grant, routine=True)
    assert s.send.call_count == 2
    assert s.send.call_args.args[0] == "/api/v2/user/current-routine"
    after = dal.jefit_status(s.run.a)
    assert after["routine"]["name"] == "A" and after["synced"] == before["synced"]
    profile = SimpleNamespace(id=s.run.a, timezone=lab.ZONE, is_active=True)
    reader = profile_workouts.ProfileWorkoutReader(dal, profile, lab.DAY, s.today)
    assert reader.strength()["observed_sessions"] == 1
    assert reader.daily()[0]["strength_volume_kg"] > 0
    assert dal.jefit_status(s.run.b).get("routine") is None
    s.api.stop(s.owner, s.run.a, s.source.id)
    assert dal.jefit_status(s.run.a)["state"] == "disconnected"
    assert not dal.jefit_status(s.run.a).get("routine")


def test_empty_closed_window_is_current_without_a_workout(daily):
    s = daily
    with s.run.pool.connection() as conn:
        s.today = conn.execute(
            "SELECT (now() AT TIME ZONE %s)::date", (lab.ZONE,)
        ).fetchone()[0]
    yesterday = s.today - timedelta(days=1)
    s.decision = replace(s.decision, first=yesterday, last=s.today, overlap_days=1)
    ops.grant(s)
    s.api.activate_daily(s.owner, s.run.a, s.source.id, s.grant, yesterday)
    s.send.return_value = lab.data()
    assert s.read().coverage == "empty"
    health = PostgresDal(s.run.pool).jefit_status(s.run.a)
    assert health["state"] == "current"
    assert health["synced"] and health["through"] == yesterday
    assert health["workout"] is health["updated"] is None


def test_schedule_requires_activation_and_follows_source_clock(daily):
    from datetime import datetime, timezone
    from pete_e.cli.jefit_schedule import due_grants

    s = daily
    ops.grant(s)

    def due(hour=0, minute=0, routine=False, month=10, backfill=False, day=2):
        instant = datetime(2026, month, day, hour, minute, tzinfo=timezone.utc)
        return due_grants(s.run.pool, routine, now=instant, backfill=backfill)

    assert due() == []
    s.api.activate_daily(s.owner, s.run.a, s.source.id, s.grant, lab.DAY)
    assert due() == [(s.run.a, s.grant)]
    assert due(routine=True) == []
    assert due(minute=5, routine=True) == [(s.run.a, s.grant)]
    assert due(minute=10, backfill=True) == [(s.run.a, s.grant)]
    assert due(hour=16, minute=10, backfill=True) == [(s.run.a, s.grant)]
    assert due(hour=22, minute=10, backfill=True) == [(s.run.a, s.grant)]
    assert due(hour=23, minute=10, backfill=True) == []
    assert due(hour=4) == []
    assert due(hour=5, month=12) == []
    assert due(hour=1, month=12) == [(s.run.a, s.grant)]
    for minute, routine, history in [
        (0, False, False),
        (5, True, False),
        (10, False, True),
    ]:
        # London skips 01:00 in March and repeats it in October.
        assert due(0, minute, routine, 3, history, 29) == []
        assert due(1, minute, routine, 3, history, 29) == [(s.run.a, s.grant)]
        assert due(0, minute, routine, 10, history, 25) == [(s.run.a, s.grant)]
        assert due(1, minute, routine, 10, history, 25) == []
    s.api.stop(s.owner, s.run.a, s.source.id)
    assert due() == []


def test_continuous_activation_outlives_shadow_cap_and_dates(daily):
    s = daily
    s.decision = replace(s.decision, cap=1, last=lab.DAY)
    ops.grant(s)
    s.read()
    first = lab.DAY - timedelta(days=14)
    s.api.activate_daily(s.owner, s.run.a, s.source.id, s.grant, first)
    s.today += timedelta(days=1)
    s.send.return_value = lab.data()
    assert s.read().coverage == "empty"
    dal = PostgresDal(s.run.pool)
    status = dal.jefit_status(s.run.a)
    s.send.return_value = lab.data(lab.workout())
    assert s.api.daily(s.run.a, s.grant, backfill=True).coverage == "partial"
    assert s.api.daily(s.run.a, s.grant, backfill=True) is None
    after = dal.jefit_status(s.run.a)
    assert after["synced"] == status["synced"] and after["through"] == status["through"]
    profile = SimpleNamespace(id=s.run.a, timezone=lab.ZONE, is_active=True)
    reader = profile_workouts.ProfileWorkoutReader(dal, profile, first, s.today)
    assert reader.strength()["observed_sessions"] == 1
    assert s.send.call_count == 3


def test_new_daily_grants_need_activation_and_stop_at_boundary(daily):
    s = daily
    s.decision = replace(s.decision, first=None, last=None, cap=None)
    ops.grant(s)
    with pytest.raises(ConnectionUnavailable):
        s.read()
    first = lab.DAY - timedelta(days=10)
    s.api.activate_daily(s.owner, s.run.a, s.source.id, s.grant, first)
    assert s.read().coverage == "partial"
    s.send.return_value = lab.data()
    assert s.api.daily(s.run.a, s.grant, backfill=True).coverage == "empty"
    with s.run.pool.connection() as conn:
        assert (
            conn.execute(
                "SELECT min(start_date) FROM jefit_daily_reads WHERE grant_id=%s",
                (s.grant,),
            ).fetchone()[0]
            == first
        )
    s.today += timedelta(days=1)
    s.read()
    assert s.api.daily(s.run.a, s.grant, backfill=True) is None
    assert s.send.call_count == 3


@pytest.mark.parametrize("runtime", ["20261222_jefit_authority"], indirect=True)
def test_upgrade_preserves_prior_grant_until_owner_confirmation(daily):
    from pete_e.infrastructure.schema_migrations import upgrade_database

    s = daily
    s.decision = replace(s.decision, cap=1, last=lab.DAY)
    ops.grant(s)
    upgrade_database(s.run.dsn)
    assert not upgrade_database(s.run.dsn).pending_revisions
    with s.run.pool.connection() as conn:
        assert conn.execute("SELECT count(*) FROM jefit_continuous").fetchone()[0] == 0
    s.today += timedelta(days=1)
    with pytest.raises(ConnectionUnavailable):
        s.read()
    s.api.activate_daily(
        s.owner, s.run.a, s.source.id, s.grant, lab.DAY - timedelta(days=20)
    )
    s.send.return_value = lab.data()
    assert s.read().coverage == "empty"
    s.today += timedelta(days=1)
    assert s.read().coverage == "empty"
    assert s.send.call_count == 2


def test_history_covers_multiple_slices_without_rereading_days(daily):
    s = daily
    s.decision = replace(s.decision, first=None, last=None, cap=None)
    ops.grant(s)
    first = s.today - timedelta(days=130)
    s.api.activate_daily(s.owner, s.run.a, s.source.id, s.grant, first)
    s.send.return_value = lab.data()
    for _ in range(3):
        assert s.api.daily(s.run.a, s.grant, backfill=True) is None
        s.read()
        assert s.api.daily(s.run.a, s.grant, backfill=True).coverage == "empty"
        assert s.api.daily(s.run.a, s.grant, backfill=True) is None
        s.today += timedelta(days=1)
    s.read()
    assert s.api.daily(s.run.a, s.grant, backfill=True) is None
    with s.run.pool.connection() as conn:
        rows = conn.execute(
            """SELECT start_date,end_date FROM jefit_daily_reads
            WHERE grant_id=%s AND end_date<run_date-1 ORDER BY start_date""",
            (s.grant,),
        ).fetchall()
        assert rows[0][0] == first
        assert [(end - start).days + 1 for start, end in rows] == [3, 60, 60]
        assert all(a[1] + timedelta(days=1) == b[0] for a, b in zip(rows, rows[1:]))
    assert s.send.call_count == 7


def test_manual_job_after_shadow_then_combined_refresh(daily, monkeypatch):
    import json
    import time
    from pete_e.infrastructure.jefit_trial_ledger import TrialLedger
    from uuid import UUID, uuid4
    from pete_e.application.jobs import ApplicationJobService
    from pete_e.application.jefit_refresh import JefitRefresh
    from pete_e.cli.jefit_manual import refresh
    from pete_e.infrastructure.job_repository import PostgresApplicationJobRepository

    s = daily
    ops.grant(s)
    s.send.return_value = lab.data()
    assert s.read().coverage == "empty"
    with s.run.pool.connection() as conn:
        assert 0 < TrialLedger.request_delay(conn, s.source.id, 1) <= 61
        assert TrialLedger.request_delay(conn, s.source.id, 10) == 0
    first = lab.DAY - timedelta(days=10)
    s.api.activate_daily(s.owner, s.run.a, s.source.id, s.grant, first)
    plan = {
        "data": {
            "name": "A",
            "id": "u_1",
            "days": [
                {
                    "id": "u_2",
                    "user_id": int(s.source.account_id),
                    "name": "Rest",
                    "rest_day": True,
                    "day_exercises": [],
                }
            ],
        }
    }
    routine = SimpleNamespace(
        status_code=200, content=json.dumps(plan).encode(), headers={}
    )
    s.send.side_effect = [
        lab.data(lab.workout()),
        routine,
        lab.data(),
        lab.data(lab.workout()),
        routine,
    ]

    def child(args, *, input, **kwargs):
        assert args[-1] == "pete_e.cli.jefit_manual"
        outcome = refresh(s.api, *json.loads(input))
        return SimpleNamespace(stdout=json.dumps(outcome).encode())

    monkeypatch.setattr("pete_e.application.jefit_refresh.subprocess.run", child)
    jobs = ApplicationJobService(
        PostgresApplicationJobRepository(s.run.pool), start_recovery=False
    )
    try:
        for operation in ("jefit_sync", "sync"):
            target = s.api.commands.prepare(
                principal=s.owner,
                profile_id=s.run.a,
                operation=operation,
                parameters={},
            )
            action = JefitRefresh()
            job = str(uuid4())
            jobs.enqueue_callback(
                command_target=target,
                job_id=job,
                operation=operation,
                requester=s.owner.user,
                request_id=job,
                correlation_id=job,
                request_summary={},
                prepare_callback=action.prepare,
                callback=action.standalone,
                timeout_seconds=15,
            )
            deadline = time.monotonic() + 15
            while (
                jobs.get_job(job).status in ("queued", "running")
                and time.monotonic() < deadline
            ):
                time.sleep(0.05)
            assert jobs.get_job(job).status == "succeeded", jobs.get_job(
                job
            ).result_summary
            result = action.standalone()
            assert result.success, result.source_statuses
            assert result.source_statuses["JEFIT routine"] == "refreshed"
            if operation == "jefit_sync":
                assert result.source_statuses["JEFIT history"] == "one interval read"
            assert (
                s.api.daily(s.run.a, s.grant, manual=UUID(target.id)).coverage
                == "partial"
            )
    finally:
        jobs.close(wait=True)
    assert s.send.call_count == 6
    profile = SimpleNamespace(id=s.run.a, timezone=lab.ZONE, is_active=True)
    reader = profile_workouts.ProfileWorkoutReader(
        PostgresDal(s.run.pool), profile, first, s.today
    )
    assert reader.strength()["observed_sessions"] == 1


def test_reports_resolve_late_overlapping_imports_once(daily):
    from datetime import datetime, timezone
    from pete_e.application.api_services import MetricsService
    from pete_e.application.coach_reports import build_report
    from pete_e.domain.profile import UserProfile
    from pete_e.domain.running_planner import RunningGoal

    s = daily
    ops.grant(s)
    s.api.activate_daily(s.owner, s.run.a, s.source.id, s.grant, lab.DAY)
    dal = PostgresDal(s.run.pool)
    profile = UserProfile(s.run.a, "fake", "Synthetic", timezone=lab.ZONE)

    def report(kind):
        now = datetime.combine(s.today, datetime.min.time(), timezone.utc)
        return build_report(
            dal,
            profile,
            RunningGoal(),
            kind,
            MetricsService(dal)._derive_coach_state,
            now=now,
        )[kind]

    s.send.return_value = lab.data()
    s.read()
    assert report("morning")["recent"]["strength"] == []
    s.today += timedelta(days=1)
    s.send.return_value = lab.data(lab.workout())
    s.read()
    assert report("morning")["recent"]["strength"][0]["exercises"][0]["reps"] == 8
    s.today += timedelta(days=2)
    s.send.return_value = lab.data(lab.workout(1))
    s.read()
    s.read()
    recorded = report("weekly")["completed"]["recorded"]
    assert len(recorded["strength"]) == 1
    assert recorded["strength"][0]["exercises"][0]["reps"] == 9
    assert recorded["strength_sets"] == 2
    assert s.send.call_count == 3


def test_routine_revisions_are_scoped_and_append_only(daily):
    import json
    import psycopg
    from pete_e.infrastructure.coach_reads import evidence

    s = daily
    ops.grant(s)
    s.api.activate_daily(s.owner, s.run.a, s.source.id, s.grant, lab.DAY)
    body = {
        "data": {
            "name": "Base",
            "id": "r",
            "days": [
                dict(
                    id="one",
                    user_id=int(s.source.account_id),
                    name="Rest",
                    day_of_week="Sunday",
                    rest_day=True,
                    day_exercises=[],
                )
            ],
        }
    }
    s.send.return_value = SimpleNamespace(
        status_code=200, content=json.dumps(body).encode(), headers={}
    )
    s.api.daily(s.run.a, s.grant, routine=True)
    dal = PostgresDal(s.run.pool)
    with s.run.pool.connection() as conn:
        conn.execute(
            "UPDATE jefit_routines SET synced_at=clock_timestamp() WHERE grant_id=%s",
            (s.grant,),
        )
        conn.execute(
            """UPDATE jefit_routines SET routine=jsonb_set(routine,'{name}','"Edited"'),
                      synced_at=clock_timestamp() WHERE grant_id=%s""",
            (s.grant,),
        )
    status = dal.jefit_status(s.run.a)
    with s.run.pool.connection() as conn:
        now = conn.execute("SELECT clock_timestamp()").fetchone()[0]
        revisions, _ = evidence(conn, s.run.a, lab.ZONE, status, now)
        assert [r["routine"]["name"] for r in revisions] == ["Base", "Edited"]
        assert revisions[0]["routine"]["days"][0]["weekday"] == "Sunday"
        assert not evidence(conn, s.run.b, lab.ZONE, status, now)[0]
        with pytest.raises(psycopg.errors.RaiseException), conn.transaction():
            conn.execute("DELETE FROM coach_prescriptions")

    # Link to an actual retained row through the owner path, then re-read the journal.
    from uuid import uuid4
    from zoneinfo import ZoneInfo
    from psycopg.types.json import Jsonb
    from pete_e.application.coach_approvals import Approval
    from pete_e.domain.coach_calendar import Calendar
    from pete_e.infrastructure.coach_approvals import approve

    routine = revisions[-1]["routine"]
    today = now.astimezone(ZoneInfo(lab.ZONE)).date()
    routine["days"][0].update(
        rest=False,
        name="Lift",
        weekday=today.strftime("%A"),
        exercises=[dict(name="Press", exercise_id="test", targets=["5 reps"])],
    )
    with s.run.pool.connection() as conn:
        conn.execute(
            "UPDATE jefit_routines SET routine=%s,synced_at=clock_timestamp() WHERE grant_id=%s",
            (Jsonb(routine), s.grant),
        )
    status = dal.jefit_status(s.run.a)
    profile = SimpleNamespace(id=s.run.a, timezone=lab.ZONE)
    revisions, _ = dal.coach_evidence(profile, status, status["routine_synced"])
    slot = Calendar(revisions, [], today, True).day(today)["sessions"][0]
    tomorrow = today + timedelta(days=1)
    event = dict(
        kind="move",
        original=today,
        to=tomorrow,
        revision=slot["revision"],
        session_id=slot["session_id"],
    )
    approval = Approval(request_id=uuid4(), approved=True, event=event)
    with pytest.raises(ValueError):
        approve(s.run.pool, s.owner.user.id, s.run.b, approval)
    for _ in range(2):
        approve(s.run.pool, s.owner.user.id, s.run.a, approval)
    with s.run.pool.connection() as conn:
        now = conn.execute("SELECT clock_timestamp()").fetchone()[0]
        revisions, events = evidence(conn, s.run.a, lab.ZONE, status, now)
    cal = Calendar(revisions, events, today, True)
    assert not cal.day(today)["sessions"]
    moved = cal.day(tomorrow)["sessions"][0]
    assert moved["session_id"] == slot["session_id"] and len(moved["changes"]) == 1

    from pete_e.application.api_services import PlanService

    preview = PlanService(dal).for_week(today.isoformat(), profile_id=s.run.a)
    first, second, *rest = preview["jefit_schedule"]
    assert not first["sessions"] and first["moved_out"][0]["scheduled"] == tomorrow
    assert second["sessions"] == [moved] and second["provisional"]
    assert all(day["status"] == "unknown" for day in rest)
