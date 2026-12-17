"""Operator reports and immutable historical grants with disposable PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import date, timedelta
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest

from pete_e.domain.provider_connection import ConnectionUnavailable
from pete_e.domain.prescription_validation import PrescriptionValidationError
from pete_e.infrastructure.schema_migrations import upgrade_database, inspect_database
from pete_e.infrastructure.strength_completion_repository import (
    StrengthCompletionRepository,
)
from pete_e.infrastructure.wger_evidence_repository import (
    PostgresWgerEvidenceRepository,
)
from tests.integration import test_wger_evidence_integration as support

runtime = support.runtime
pytestmark = pytest.mark.integration
FIRST = date(2025, 5, 1)
CUTOFF = date(2026, 6, 1)
END = date(2026, 9, 8)


def plan(runtime, owner, *, difficulty=2, count=24, start=date(2026, 5, 4)):
    with runtime.pool.connection() as conn:
        plan_id = conn.execute(
            "INSERT INTO training_plans(profile_id,start_date,weeks,is_active) VALUES (%s,%s,1,false) RETURNING id",
            (owner, start),
        ).fetchone()[0]
        week = conn.execute(
            "INSERT INTO training_plan_weeks(plan_id,week_number) VALUES (%s,1) RETURNING id",
            (plan_id,),
        ).fetchone()[0]
        return [
            conn.execute(
                """INSERT INTO training_plan_workouts
            (week_id,day_of_week,exercise_id,sets,baseline_sets,reps,programmed_difficulty)
            VALUES (%s,1,%s,3,3,5,%s) RETURNING id""",
                (week, 73 + i % 3, difficulty),
            ).fetchone()[0]
            for i in range(count)
        ]


def fetch(runtime, binding, rows, uuids, *, identity=None, start=FIRST, end=END):
    return PostgresWgerEvidenceRepository(runtime.pool).reconcile(
        binding=binding,
        import_id=identity or uuid4(),
        start_date=start,
        end_date=end,
        workout_sets=rows,
        omissions=[],
        exercise_uuids=uuids,
        raw_logs=[
            dict(
                id=int(r.source_id),
                exercise=r.exercise_id,
                date=r.performed_at.isoformat(),
                repetitions=r.reps,
                weight=str(r.weight_kg),
            )
            for r in rows
        ],
    )


def report(repo, profile, workout, *, status="completed", performed=date(2026, 5, 4)):
    request = repo.review(
        profile_id=profile,
        workout_id=workout,
        status=status,
        performed_on=performed if status == "completed" else None,
        reason="Synthetic operator report",
    )
    repo.record(request, actor="machine:test")
    return request


def setup(runtime, *, complete=True, binding=None):
    binding = binding or support.source(runtime, runtime.a)
    uuids = {73: support.CATALOG, 74: uuid4(), 75: uuid4()}
    with runtime.pool.connection() as conn:
        for exercise, identity in uuids.items():
            conn.execute(
                "INSERT INTO wger_exercise(id,uuid,name) VALUES (%s,%s,'Synthetic') ON CONFLICT DO NOTHING",
                (exercise, identity),
            )
            conn.execute(
                "INSERT INTO exercise_programming_metadata(exercise_id,difficulty,eligible_core) VALUES (%s,2,true)",
                (exercise,),
            )
    rows = [support.row(1, day=FIRST)]
    for day in (date(2026, 5, 4), date(2026, 5, 25)):
        for exercise in uuids:
            rows.append(
                replace(support.row(len(rows) + 1, day=day), exercise_id=exercise)
            )
    identity = uuid4()
    fetch(runtime, binding, rows, uuids, identity=identity)
    ids = plan(runtime, runtime.a)
    repo = StrengthCompletionRepository(runtime.pool)
    requests = [report(repo, runtime.a, w) for w in ids] if complete else []
    return SimpleNamespace(
        repo=repo,
        binding=binding,
        rows=rows,
        uuids=uuids,
        identity=identity,
        ids=ids,
        requests=requests,
    )


def test_reports_scope_corrections_retry_retention_and_constraints(runtime):
    s = setup(runtime, complete=False)
    b_ids = plan(runtime, runtime.b, count=1)
    with pytest.raises(ConnectionUnavailable):
        report(s.repo, runtime.b, s.ids[0])
    request = report(s.repo, runtime.a, s.ids[0])
    other = report(s.repo, runtime.b, b_ids[0])
    correction = report(s.repo, runtime.a, s.ids[0], status="unknown")
    assert s.repo.record(request, actor="machine:test") == request["id"]
    assert support.query(
        runtime,
        "SELECT report_id::text FROM strength_completion_current WHERE profile_id=%s",
        (runtime.a,),
    ) == [(correction["id"],)]
    with pytest.raises(ValueError, match="different content"):
        s.repo.record({**request, "reason": "different"}, actor="machine:test")
    assert support.query(
        runtime, "SELECT count(*) FROM strength_completion_reports"
    ) == [(3,)]
    for sql, params in [
        (
            "UPDATE strength_completion_reports SET status='unknown' WHERE id=%s",
            (request["id"],),
        ),
        ("DELETE FROM strength_completion_reports WHERE id=%s", (request["id"],)),
        (
            "UPDATE strength_completion_current SET report_id=%s WHERE profile_id=%s",
            (other["id"], runtime.a),
        ),
        (
            "UPDATE training_plans SET profile_id=%s WHERE id=%s",
            (runtime.b, request["prescription"]["plan_id"]),
        ),
        ("DELETE FROM user_profiles WHERE id=%s", (runtime.a,)),
    ]:
        with pytest.raises(psycopg.Error), runtime.pool.connection() as conn:
            conn.execute(sql, params)


def test_review_rechecks_prescription_and_previous_report_before_writing(runtime):
    s = setup(runtime, complete=False)
    pending = s.repo.review(
        profile_id=runtime.a,
        workout_id=s.ids[0],
        status="completed",
        performed_on=date(2026, 5, 4),
        reason="review",
    )
    report(s.repo, runtime.a, s.ids[0], status="not_completed")
    with pytest.raises(ConnectionUnavailable, match="report changed"):
        s.repo.record(pending, actor="machine:test")
    another = s.repo.review(
        profile_id=runtime.a,
        workout_id=s.ids[1],
        status="completed",
        performed_on=date(2026, 5, 4),
        reason="review",
    )
    support.query(
        runtime,
        "UPDATE training_plan_workouts SET reps=6 WHERE id=%s RETURNING id",
        (s.ids[1],),
    )
    with pytest.raises(ConnectionUnavailable, match="prescription changed"):
        s.repo.record(another, actor="machine:test")
    assert support.query(
        runtime, "SELECT count(*) FROM strength_completion_reports"
    ) == [(1,)]


def test_invalid_prescription_cannot_be_confirmed_as_completed(runtime):
    s = setup(runtime, complete=False)
    support.query(
        runtime,
        "UPDATE training_plan_workouts SET sets=0 WHERE id=%s RETURNING id",
        (s.ids[0],),
    )
    with pytest.raises(PrescriptionValidationError, match="invalid sets"):
        report(s.repo, runtime.a, s.ids[0])
    assert support.query(
        runtime, "SELECT count(*) FROM strength_completion_reports"
    ) == [(0,)]


def historical_grant(runtime, binding):
    """A retained v15 grant and its pointer, independent of the application."""
    identity = uuid4()
    with runtime.pool.connection() as conn:
        conn.execute(
            """INSERT INTO strength_difficulty_grants
            (id,profile_id,connection_id,as_of_date,cap,inputs)
            VALUES (%s,%s,%s,%s,3,'{}')""",
            (identity, runtime.a, binding.id, CUTOFF),
        )
        conn.execute(
            "INSERT INTO strength_difficulty_current VALUES (%s,%s,%s)",
            (runtime.a, binding.id, identity),
        )
    return identity


def test_reports_never_create_or_repoint_historical_grants(runtime):
    s = setup(runtime)
    assert support.query(
        runtime, "SELECT count(*) FROM strength_difficulty_grants"
    ) == [(0,)]
    assert support.query(
        runtime, "SELECT count(*) FROM strength_difficulty_current"
    ) == [(0,)]
    grant = historical_grant(runtime, s.binding)
    report(s.repo, runtime.a, s.ids[0], status="unknown")
    report(s.repo, runtime.a, s.ids[0])
    fetch(runtime, s.binding, [replace(r, weight_kg=None) for r in s.rows], s.uuids)
    assert support.query(runtime, "SELECT id,cap FROM strength_difficulty_grants") == [
        (grant, 3)
    ]
    assert support.query(
        runtime,
        "SELECT profile_id,connection_id,grant_id FROM strength_difficulty_current",
    ) == [(runtime.a, s.binding.id, grant)]


def test_default_changes_disconnect_and_inactivity_never_redirect(runtime):
    s = setup(runtime)
    support.query(runtime, "UPDATE user_profiles SET is_default=false RETURNING id")
    support.query(
        runtime,
        "UPDATE user_profiles SET is_default=true WHERE id=%s RETURNING id",
        (runtime.b,),
    )
    runtime.repository.disconnect(s.binding)
    correction = report(s.repo, runtime.a, s.ids[0], status="unknown")
    assert correction["profile_id"] == runtime.a
    assert correction["previous_id"] == s.requests[0]["id"]
    support.query(
        runtime,
        "UPDATE user_profiles SET is_active=false WHERE id=%s RETURNING id",
        (runtime.a,),
    )
    with pytest.raises(ConnectionUnavailable):
        report(s.repo, runtime.a, s.ids[0], status="unknown")
    assert support.query(
        runtime, "SELECT count(*) FROM strength_difficulty_grants"
    ) == [(0,)]


def test_concurrent_report_retries_converge(runtime):
    s = setup(runtime)
    with ThreadPoolExecutor(max_workers=2) as executor:
        list(
            executor.map(
                lambda _: s.repo.record(s.requests[0], actor="machine:test"), range(2)
            )
        )
    assert support.query(
        runtime, "SELECT count(*) FROM strength_difficulty_grants"
    ) == [(0,)]
    assert support.query(
        runtime, "SELECT count(*) FROM strength_completion_reports"
    ) == [(24,)]


@pytest.mark.parametrize("commit_loss", [False, True])
def test_atomic_failures_and_lost_commit_responses_retry_without_cross_profile_effects(
    runtime, monkeypatch, commit_loss
):
    s = setup(runtime, complete=False)
    b_id = plan(runtime, runtime.b, count=1)[0]
    request = s.repo.review(
        profile_id=runtime.a,
        workout_id=s.ids[0],
        status="completed",
        performed_on=date(2026, 5, 4),
        reason="fault test",
    )
    original = s.repo.evidence.cursor
    needle = "INSERT INTO strength_completion_current"

    class FaultCursor:
        def __init__(self, cur):
            self.cur = cur

        def __getattr__(self, name):
            return getattr(self.cur, name)

        def execute(self, sql, params=()):
            if needle in sql and not commit_loss:
                raise OSError("synthetic transaction failure")
            return self.cur.execute(sql, params)

    @contextmanager
    def faulty():
        with original() as cur:
            yield FaultCursor(cur)
        if commit_loss:
            raise OSError("synthetic lost commit response")

    def execute():
        return s.repo.record(request, actor="machine:test")

    monkeypatch.setattr(s.repo.evidence, "cursor", faulty)
    with pytest.raises(OSError):
        execute()
    table = "strength_completion_reports"
    assert support.query(runtime, f"SELECT count(*) FROM {table}") == [
        (int(commit_loss),)
    ]
    other_repo = StrengthCompletionRepository(runtime.pool)
    b_report = report(other_repo, runtime.b, b_id)
    monkeypatch.setattr(s.repo.evidence, "cursor", original)
    execute()
    assert support.query(
        runtime,
        "SELECT report_id::text FROM strength_completion_current WHERE profile_id=%s",
        (runtime.b,),
    ) == [(b_report["id"],)]
    assert support.query(
        runtime, f"SELECT count(*) FROM {table} WHERE profile_id=%s", (runtime.a,)
    ) == [(1,)]


def test_source_lease_serializes_disconnect_while_other_profile_reports_proceed(
    runtime,
):
    s = setup(runtime, complete=False)
    b_id = plan(runtime, runtime.b, count=1)[0]
    started = Event()

    def disconnect():
        started.set()
        runtime.repository.disconnect(s.binding)

    with ThreadPoolExecutor(max_workers=1) as executor:
        with runtime.repository.lease(s.binding):
            pending = executor.submit(disconnect)
            assert started.wait(2)
            report(s.repo, runtime.b, b_id)
            assert not pending.done()
        pending.result(timeout=5)
    # Selection preserves the historical binding. Execution requires a live lease.
    binding = runtime.repository.select("wger", profile_id=runtime.a)
    assert binding.id == s.binding.id
    with pytest.raises(ConnectionUnavailable, match="disconnected"):
        with runtime.repository.lease(binding):
            pytest.fail("Disconnected source granted an execution lease")


def test_grant_constraints_reject_wrong_owner_skipped_caps_and_mutation(runtime):
    s = setup(runtime)
    grant_id = historical_grant(runtime, s.binding)
    for sql, params in [
        (
            "UPDATE strength_difficulty_grants SET cap=9 WHERE id=%s",
            (grant_id,),
        ),
        ("DELETE FROM strength_difficulty_grants WHERE id=%s", (grant_id,)),
        (
            "INSERT INTO strength_difficulty_current VALUES (%s,%s,%s)",
            (runtime.b, s.binding.id, grant_id),
        ),
        (
            "INSERT INTO strength_difficulty_grants VALUES (%s,%s,%s,NULL,%s,9,'{}')",
            (uuid4(), runtime.a, s.binding.id, CUTOFF),
        ),
        (
            "INSERT INTO strength_difficulty_grants VALUES (%s,%s,%s,%s,%s,4,'{}')",
            (
                uuid4(),
                runtime.a,
                s.binding.id,
                grant_id,
                CUTOFF + timedelta(days=55),
            ),
        ),
    ]:
        with pytest.raises(psycopg.Error), runtime.pool.connection() as conn:
            conn.execute(sql, params)


def test_upgrade_from_14_retains_history_without_creating_reports(
    disposable_database_factory,
):
    dsn = disposable_database_factory("completionretention")
    upgrade_database(dsn, target_revision="20260908_wger_owned_evidence")
    tables = [
        "exercise_difficulty_unlock_state",
        "training_max",
        "strength_evidence_quarantine",
        "wger_logs",
        "training_plans",
        "wger_evidence_imports",
    ]
    with psycopg.connect(dsn) as conn:
        conn.execute("UPDATE exercise_difficulty_unlock_state SET current_cap=9")
        conn.execute(
            "INSERT INTO training_max(lift_code,tm_kg,source,measured_at) VALUES ('bench',100,'legacy','2025-01-01')"
        )
        before = {t: conn.execute(f"SELECT * FROM {t}").fetchall() for t in tables}
    upgrade_database(dsn)
    assert inspect_database(dsn).compatible
    assert upgrade_database(dsn).pending_revisions == ()
    with psycopg.connect(dsn) as conn:
        assert {
            t: conn.execute(f"SELECT * FROM {t}").fetchall() for t in tables
        } == before
        assert conn.execute(
            "SELECT count(*) FROM strength_completion_reports"
        ).fetchone() == (0,)
        assert conn.execute(
            "SELECT count(*) FROM strength_difficulty_grants"
        ).fetchone() == (0,)
