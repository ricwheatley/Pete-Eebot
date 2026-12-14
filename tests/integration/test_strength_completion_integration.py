"""Retained completion/unlock authority with real disposable PostgreSQL."""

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
from pete_e.infrastructure.postgres_dal import PostgresDal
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
LATER = date(2026, 8, 3)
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


def setup(runtime, *, later=False, complete=True, binding=None):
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
    if later:
        more = plan(runtime, runtime.a, difficulty=3, count=8, start=date(2026, 7, 6))
        requests += [
            report(repo, runtime.a, w, performed=date(2026, 7, 6)) for w in more
        ]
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


def test_unknown_reports_and_date_exercise_logs_do_not_unlock(runtime):
    s = setup(runtime, complete=False)
    result = s.repo.difficulty(runtime.a, as_of_date=CUTOFF)
    assert result["current_cap"] == 2 and not result["evidence"]["available"]
    assert support.query(
        runtime, "SELECT count(*) FROM strength_difficulty_grants"
    ) == [(0,)]


def test_unlocks_and_exact_retries_preserve_independent_profile_and_legacy_history(
    runtime,
):
    s = setup(runtime, later=True)
    support.query(
        runtime,
        "UPDATE exercise_difficulty_unlock_state SET current_cap=10 RETURNING scope",
    )
    b = support.source(
        runtime, runtime.b, legacy=False, url="https://other.example/api/v2"
    )
    fetch(runtime, b, s.rows, s.uuids)
    first = PostgresDal(runtime.pool).get_exercise_difficulty_cap(
        profile_id=runtime.a, as_of_date=CUTOFF
    )
    assert first["current_cap"] == 3 and first["evidence"]["available"]
    assert first["evidence"]["completed_occurrences"] == 24
    fetch(runtime, s.binding, s.rows, s.uuids, identity=s.identity)
    assert (
        s.repo.difficulty(runtime.a, as_of_date=CUTOFF)["grant_id"] == first["grant_id"]
    )
    second = s.repo.difficulty(runtime.a, as_of_date=LATER)
    assert second["current_cap"] == 4 and second["evidence"]["available"]
    assert (
        s.repo.difficulty(runtime.a, as_of_date=LATER)["grant_id"] == second["grant_id"]
    )
    assert s.repo.difficulty(runtime.b, as_of_date=LATER)["current_cap"] == 2
    assert support.query(
        runtime, "SELECT count(*) FROM strength_difficulty_grants"
    ) == [(2,)]
    assert support.query(
        runtime, "SELECT current_cap FROM exercise_difficulty_unlock_state"
    ) == [(10,)]


@pytest.mark.parametrize(
    "change", ["refetch", "report", "prescription", "uuid", "failure"]
)
def test_changes_withhold_grants_and_reassessment_retains_history(runtime, change):
    s = setup(runtime)
    first = s.repo.difficulty(runtime.a, as_of_date=CUTOFF)
    assert first["current_cap"] == 3
    if change == "refetch":
        fetch(runtime, s.binding, s.rows, s.uuids)
    elif change == "report":
        report(s.repo, runtime.a, s.ids[0], status="not_completed")
    elif change == "prescription":
        support.query(
            runtime,
            "UPDATE training_plan_workouts SET reps=6 WHERE id=%s RETURNING id",
            (s.ids[0],),
        )
    elif change == "uuid":
        support.query(
            runtime,
            "UPDATE wger_exercise SET uuid=%s WHERE id=73 RETURNING id",
            (uuid4(),),
        )
    else:
        PostgresWgerEvidenceRepository(runtime.pool).failure(
            binding=s.binding,
            start_date=CUTOFF - timedelta(days=1),
            end_date=CUTOFF - timedelta(days=1),
        )
    invalid = s.repo.difficulty(runtime.a, as_of_date=CUTOFF)
    assert (
        invalid["current_cap"] == 2
        and invalid["evidence"]["reason"] == "reassessment_required"
    )
    if change in {"refetch", "report"}:
        rebuilt = s.repo.difficulty(runtime.a, as_of_date=CUTOFF, reassess=True)
        assert rebuilt["current_cap"] == (3 if change == "refetch" else 2)
    else:
        with pytest.raises(ConnectionUnavailable):
            s.repo.difficulty(runtime.a, as_of_date=CUTOFF, reassess=True)
        assert support.query(
            runtime, "SELECT grant_id::text FROM strength_difficulty_current"
        ) == [(first["grant_id"],)]
    assert (
        support.query(runtime, "SELECT count(*) FROM strength_difficulty_grants")[0][0]
        >= 1
    )


def test_default_changes_disconnect_and_inactivity_never_redirect(runtime):
    s = setup(runtime)
    first = s.repo.difficulty(runtime.a, as_of_date=CUTOFF)
    support.query(runtime, "UPDATE user_profiles SET is_default=false RETURNING id")
    support.query(
        runtime,
        "UPDATE user_profiles SET is_default=true WHERE id=%s RETURNING id",
        (runtime.b,),
    )
    assert (
        s.repo.difficulty(runtime.a, as_of_date=CUTOFF)["grant_id"] == first["grant_id"]
    )
    runtime.repository.disconnect(s.binding)
    assert s.repo.difficulty(runtime.a)["current_cap"] == 2
    support.query(
        runtime,
        "UPDATE provider_connections SET connected=true WHERE id=%s RETURNING id",
        (s.binding.id,),
    )
    assert s.repo.difficulty(runtime.a, as_of_date=CUTOFF)["current_cap"] == 3
    support.query(
        runtime,
        "UPDATE user_profiles SET is_active=false WHERE id=%s RETURNING id",
        (runtime.a,),
    )
    assert s.repo.difficulty(runtime.a)["current_cap"] == 2
    with pytest.raises(ConnectionUnavailable):
        report(s.repo, runtime.a, s.ids[0], status="unknown")
    assert support.query(
        runtime, "SELECT count(*) FROM strength_difficulty_grants"
    ) == [(1,)]


def test_concurrent_evaluation_and_report_retries_converge(runtime):
    s = setup(runtime)
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(
            executor.map(
                lambda _: s.repo.difficulty(runtime.a, as_of_date=CUTOFF), range(2)
            )
        )
    assert results[0]["grant_id"] == results[1]["grant_id"]
    with ThreadPoolExecutor(max_workers=2) as executor:
        list(
            executor.map(
                lambda _: s.repo.record(s.requests[0], actor="machine:test"), range(2)
            )
        )
    assert support.query(
        runtime, "SELECT count(*) FROM strength_difficulty_grants"
    ) == [(1,)]
    assert support.query(
        runtime, "SELECT count(*) FROM strength_completion_reports"
    ) == [(24,)]


@pytest.mark.parametrize("operation", ["report", "grant"])
@pytest.mark.parametrize("commit_loss", [False, True])
def test_atomic_failures_and_lost_commit_responses_retry_without_cross_profile_effects(
    runtime, monkeypatch, operation, commit_loss
):
    s = setup(runtime, complete=operation == "grant")
    b_id = plan(runtime, runtime.b, count=1)[0]
    request = s.repo.review(
        profile_id=runtime.a,
        workout_id=s.ids[0],
        status="completed",
        performed_on=date(2026, 5, 4),
        reason="fault test",
    )
    original = s.repo.evidence.cursor
    needle = (
        "INSERT INTO strength_completion_current"
        if operation == "report"
        else "INSERT INTO strength_difficulty_current"
    )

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
        if operation == "report":
            return s.repo.record(request, actor="machine:test")
        return s.repo.difficulty(runtime.a, as_of_date=CUTOFF)

    monkeypatch.setattr(s.repo.evidence, "cursor", faulty)
    with pytest.raises(OSError):
        execute()
    table = (
        "strength_completion_reports"
        if operation == "report"
        else "strength_difficulty_grants"
    )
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
        with s.repo._scope(runtime.a):
            pending = executor.submit(disconnect)
            assert started.wait(2)
            report(s.repo, runtime.b, b_id)
            assert not pending.done()
        pending.result(timeout=5)
    assert s.repo.difficulty(runtime.a)["current_cap"] == 2


@pytest.mark.parametrize(
    "change", ["unknown_load", "empty", "stale", "unknown_difficulty"]
)
def test_unavailable_operational_inputs_cannot_authorize_a_cap(
    runtime, monkeypatch, change
):
    s = setup(runtime)
    if change == "unknown_load":
        fetch(runtime, s.binding, [replace(r, weight_kg=None) for r in s.rows], s.uuids)
    elif change == "empty":
        fetch(runtime, s.binding, [], s.uuids)
    elif change == "unknown_difficulty":
        support.query(
            runtime,
            "UPDATE training_plan_workouts SET programmed_difficulty=NULL RETURNING id",
        )
    else:
        from pete_e.infrastructure import strength_completion_repository as module
        from pete_e.domain.strength_facts import evidence_status
        from datetime import datetime, timezone

        assert s.repo.difficulty(runtime.a, as_of_date=CUTOFF)["current_cap"] == 3
        monkeypatch.setattr(
            module,
            "evidence_status",
            lambda e: evidence_status(
                e, now=datetime.now(timezone.utc) + timedelta(days=8)
            ),
        )
    result = s.repo.difficulty(runtime.a, as_of_date=CUTOFF)
    assert result["current_cap"] == 2 and not result["evidence"]["available"]


def test_grant_constraints_reject_wrong_owner_skipped_caps_and_mutation(runtime):
    s = setup(runtime)
    first = s.repo.difficulty(runtime.a, as_of_date=CUTOFF)
    for sql, params in [
        (
            "UPDATE strength_difficulty_grants SET cap=9 WHERE id=%s",
            (first["grant_id"],),
        ),
        ("DELETE FROM strength_difficulty_grants WHERE id=%s", (first["grant_id"],)),
        (
            "INSERT INTO strength_difficulty_current VALUES (%s,%s,%s)",
            (runtime.b, s.binding.id, first["grant_id"]),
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
                first["grant_id"],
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
