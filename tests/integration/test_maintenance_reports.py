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
