"""Exercise the production registry and job persistence in disposable PostgreSQL."""

from uuid import uuid4

import pytest

from pete_e.application.jobs import ApplicationJobService
from pete_e.infrastructure import maintenance, postgres_dal
from pete_e.infrastructure.job_repository import PostgresApplicationJobRepository
from tests.integration import test_jefit_daily as support

runtime = support.runtime
prepared = support.prepared
daily = support.daily
pytestmark = pytest.mark.integration


def test_maintenance_uses_live_grants_and_persists_owner_reports(daily, monkeypatch):
    s = daily
    monkeypatch.setattr(postgres_dal, "get_pool", lambda: s.run.pool)
    support.ops.grant(s)
    assert "Daily activation missing" in maintenance.jefit()
    s.api.activate_daily(s.owner, s.run.a, s.source.id, s.grant, support.lab.DAY)
    s.read()
    assert "Daily activation recorded" in maintenance.jefit()
    assert "Any Apple data 0/50" in maintenance.apple()
    with pytest.raises(Exception, match="read-only"):
        maintenance._rows(
            "UPDATE user_profiles SET is_active=true WHERE false RETURNING id"
        )
    repo = PostgresApplicationJobRepository(s.run.pool)
    jobs = ApplicationJobService(repo, start_recovery=False)
    job_id = "maintenance-" + uuid4().hex
    task = maintenance.PACKAGES["jefit"]
    try:
        jobs.enqueue_callback(
            job_id=job_id,
            operation="maintenance",
            requester=s.owner.user,
            request_id=job_id,
            correlation_id=job_id,
            request_summary={"package": "jefit"},
            callback=lambda: maintenance.execute(task),
            result_summary_builder=lambda _: task.title,
            result_output_builder=str,
            timeout_seconds=30,
        )
    finally:
        jobs.close(wait=True)
    record = repo.get(job_id)
    assert record.status == "succeeded"
    assert "Daily activation recorded" in record.stdout_summary
    assert str(s.grant) not in record.stdout_summary
    assert str(s.source.id) not in record.stdout_summary


def test_jefit_setup_validates_owner_and_keeps_shadow_separate(daily, monkeypatch):
    from dataclasses import replace
    from datetime import timedelta
    from pete_e.infrastructure import jefit_setup

    s = daily
    monkeypatch.setattr(jefit_setup, "date_in_zone", lambda zone: s.today)
    support.ops.grant(s)
    pool, user = s.run.pool, s.owner.user
    assert not jefit_setup.previews(pool, replace(user, id=user.id + 9999))
    (row,) = jefit_setup.previews(pool, user)
    assert not row["active"] and not row["blocked"] and row["remaining"] == 4
    assert not row["reserved"]
    s.read()
    (row,) = jefit_setup.previews(pool, user)
    assert row["remaining"] == 3 and row["reserved"] and row["observed"]
    assert row["local_date"] == s.today and row["operation"] == "sessions"
    first = support.lab.DAY

    def activate(day):
        jefit_setup.activate(pool, user, str(s.grant), day.isoformat(), s.api)

    with pytest.raises(ValueError):
        activate(first - timedelta(days=1))
    from pete_e.application.user_service import UserService
    from pete_e.infrastructure.user_repository import PostgresUserRepository
    from pete_e.cli.jefit_activate import activate_session

    users = UserService(PostgresUserRepository(pool))
    session = users.create_session(user)
    activate_session(pool, session.token, str(s.grant), first.isoformat())
    users.revoke_session_token(session.token)
    with pytest.raises(SystemExit):
        activate_session(pool, session.token, str(s.grant), first.isoformat())
    activate(first)
    with pytest.raises(ValueError):
        activate(s.today)
    (row,) = jefit_setup.previews(pool, user)
    assert row["active"] and row["boundary"].date() == first
    assert s.send.call_count == 1
