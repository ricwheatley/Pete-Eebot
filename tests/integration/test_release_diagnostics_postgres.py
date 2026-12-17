"""Owner projections over guarded synthetic PostgreSQL. No provider requests."""

from datetime import datetime, timezone

import pytest

from pete_e.application import release_diagnostics
from pete_e.cli.profile_jobs import scheduled_targets
from pete_e.infrastructure.command_target_repository import CommandTargetRepository
from pete_e.infrastructure.release_reads import summary
from tests.integration import test_training_retirement_r0_postgres as audit
from tests.integration.test_profile_commands_integration import user

pytestmark = pytest.mark.integration
runtime = audit.runtime
prepared = audit.prepared
daily = audit.daily


def test_owner_overview_counts_dependencies_without_identifying_profiles(
    daily, monkeypatch
):
    db = audit.switched(daily)
    owner = user(db, None, role="owner", suffix="release-owner")
    monkeypatch.setattr(release_diagnostics, "get_database_url", lambda: db.dsn)
    with db.pool.connection() as conn:
        conn.execute(
            "UPDATE user_profiles SET is_active=false WHERE id NOT IN (%s,%s)",
            (db.a, db.b),
        )
    for profile in (None, db.a, db.b):
        audit.legacy_block(db, profile, "sensitive program label")
    repo = CommandTargetRepository(db.pool)
    now = datetime(2026, 10, 5, 11, tzinfo=timezone.utc)
    a, b = list(scheduled_targets("daily", repository=repo, now=now))
    assert summary(db.pool)["dependencies"]["unresolved"] == 0
    audit.historical_target(db, profile=db.b, operation="sunday_review")
    with db.pool.connection() as conn:
        for row, outcome in ((a, "failed"), (b, "succeeded")):
            conn.execute(
                """INSERT INTO application_jobs
            (id,operation,status,request_id,correlation_id,command_target_id,stderr_summary,created_at)
            VALUES (%s,'daily',%s,'request','correlation',%s,'private traceback',clock_timestamp())""",
                (str(row.id), outcome, row.id),
            )
        conn.execute("""INSERT INTO application_jobs
            (id,operation,status,request_id,correlation_id)
            VALUES ('hidden','private operation','queued','request','correlation')""")
    view = release_diagnostics.overview(owner, lambda: db.pool)
    assert view["schema"]["compatible"]
    result = view["database"]
    dependencies = result["dependencies"]
    assert dependencies["profiles"] == 2
    assert dependencies["jefit"] == dependencies["retained"] == 1
    assert dependencies["unfenced"] == dependencies["relying"] == 1
    assert dependencies["unowned"] == dependencies["open_jobs"] == 1
    assert dependencies["unresolved"] == 1
    assert dependencies["rollback"] == dependencies["offline"] == 0
    assert result["feeds"]["connections"] == 1
    assert result["feeds"]["routines_current"] == 0
    assert result["jobs"]["daily"]["status"] == "succeeded"
    assert result["jobs"]["daily"]["failures"] == 1
    for text in ("private", "sensitive program label", "release-owner", str(a.id)):
        assert text not in str(result)
    with db.pool.connection() as conn:
        conn.execute("UPDATE application_jobs SET status='cancelled' WHERE id='hidden'")
    audit.stage(db, rollback=True)
    rolled = summary(db.pool)["dependencies"]
    assert rolled["rollback"] == 1 and rolled["jefit"] == 0
    assert rolled["retained"] == 1


def test_refresh_counts_exclude_stale_routines_and_isolate_provider_failure(
    daily, monkeypatch
):
    from pete_e.infrastructure import jefit_dashboard

    db = audit.switched(daily)
    with db.pool.connection() as conn:
        conn.execute(
            """INSERT INTO jefit_routines(grant_id,routine)
            VALUES (%s, '{"id":1,"name":"private routine","days":[{"id":1}]}')""",
            (daily.grant,),
        )
    fresh = summary(db.pool)
    assert fresh["feeds"]["routines_current"] == 1
    assert "private routine" not in str(fresh)
    with db.pool.connection() as conn:
        conn.execute(
            "UPDATE jefit_routines SET synced_at=now()-interval '365 days' WHERE grant_id=%s",
            (daily.grant,),
        )
    assert summary(db.pool)["feeds"]["routines_current"] == 0

    def unavailable(cur):
        assert (
            cur.execute("SHOW transaction_read_only").fetchone()[
                "transaction_read_only"
            ]
            == "on"
        )
        raise RuntimeError("private failure")

    monkeypatch.setattr(jefit_dashboard, "release_counts", unavailable)
    result = summary(db.pool)
    assert result["feeds"] is None
    assert result["dependencies"] == fresh["dependencies"]
