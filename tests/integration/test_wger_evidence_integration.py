"""Disposable PostgreSQL proof. Provider reads below are synthetic, never live."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from threading import Event
from uuid import UUID, uuid4

import psycopg
import pytest

from pete_e.application.exceptions import ConflictError
from pete_e.application.strength_test import (
    ManagedStrengthTestContext,
    StrengthTestService,
)
from pete_e.application.wger_workout_sync import run_wger_workout_sync
from pete_e.domain.provider_connection import ConnectionUnavailable
from pete_e.domain.wger_workouts import (
    WgerWorkoutSet,
    WgerWorkoutOmission,
    WgerOutcomeOmissionReason,
)
from pete_e.infrastructure.connection_credentials import ConnectionAccess
from pete_e.infrastructure.postgres_dal import PostgresDal
from pete_e.infrastructure.schema_migrations import upgrade_database, inspect_database
from pete_e.infrastructure.wger_client import WgerClient
from pete_e.infrastructure.wger_evidence_repository import (
    PostgresWgerEvidenceRepository,
)
from pete_e.infrastructure.wger_workout_ingestor import WgerWorkoutLogIngestor
from tests.integration import test_provider_connections_integration as connections
from tests.integration.test_profile_strength_evidence_integration import (
    _create_managed_assessment,
)

runtime = connections.runtime
pytestmark = pytest.mark.integration
START = date(2026, 9, 7)
END = START + timedelta(days=6)
CATALOG = UUID("00000000-0000-4000-8000-000000000073")


def source(runtime, profile, *, legacy=True, installation=None, url=None):
    candidate = connections.binding(profile, "wger", legacy=legacy)
    candidate = replace(
        candidate,
        installation_id=installation or candidate.installation_id,
        server_url=url or candidate.server_url,
    )
    result = connections.activate(
        runtime,
        candidate,
        dict(
            account_id=candidate.account_id,
            installation_id=str(candidate.installation_id),
            server_url=candidate.server_url,
            api_key="synthetic-key",
        ),
    )
    with runtime.pool.connection() as conn:
        conn.execute(
            "INSERT INTO wger_exercise(id,uuid,name) VALUES (73,%s,'Synthetic bench') ON CONFLICT(id) DO UPDATE SET uuid=EXCLUDED.uuid",
            (CATALOG,),
        )
    return result


def row(log_id=1, *, day=START, weight=100, session=1):
    return WgerWorkoutSet(
        str(log_id),
        str(session) if session else None,
        datetime.combine(day, datetime.min.time(), timezone.utc),
        day,
        73,
        1,
        5,
        Decimal(str(weight)) if weight is not None else None,
        2,
    )


def reconcile(
    runtime, binding, rows=(), *, omissions=(), start=START, end=END, import_id=None
):
    # Repository contracts can model disabled sources offline. Public ingestor/DAL
    # and assessment gates are tested separately and never bypassed in production.
    raw = [
        dict(
            id=int(r.source_id),
            session=int(r.session_id) if r.session_id else None,
            date=r.performed_at.isoformat(),
            exercise=r.exercise_id,
            repetitions=getattr(r, "reps", None),
            weight=str(getattr(r, "weight_kg", None)),
        )
        for r in [*rows, *omissions]
    ]
    return PostgresWgerEvidenceRepository(runtime.pool).reconcile(
        binding=binding,
        import_id=import_id or uuid4(),
        start_date=start,
        end_date=end,
        workout_sets=list(rows),
        omissions=list(omissions),
        raw_logs=raw,
        exercise_uuids={73: CATALOG},
    )


def read(runtime, binding, start=START, end=END):
    return PostgresWgerEvidenceRepository(runtime.pool).read(
        binding, exercise_ids=[73], start_date=start, end_date=end
    )


def query(runtime, sql, params=()):
    with runtime.pool.connection() as conn:
        return conn.execute(sql, params).fetchall()


def assessment(runtime, owner):
    with runtime.pool.connection() as conn:
        episode, stage, week = _create_managed_assessment(
            conn, profile_id=owner, start_date=START
        )
        plan = conn.execute(
            "SELECT plan_id FROM training_plan_weeks WHERE id=%s", (week,)
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO training_plan_workouts(week_id,day_of_week,exercise_id,sets,baseline_sets,reps,is_cardio) VALUES (%s,1,73,1,1,1,false)",
            (week,),
        )
    return ManagedStrengthTestContext(owner, episode, stage, plan)


def bound_ingestor(runtime, binding, logs, *, fail=False, repository=None):
    access = ConnectionAccess(binding, runtime.repository, runtime.credentials)
    client = WgerClient(
        connection_access=access, credentials={"api_key": "synthetic-key"}
    )

    def send(method, path, **kwargs):
        assert method == "GET"
        client._headers()  # Real bound credential reload/identity check; no HTTP.
        if fail:
            raise RuntimeError("synthetic provider failure")
        if "/exercise/73/" in path:
            return dict(id=73, uuid=str(CATALOG))
        if "workoutlog" in path:
            return dict(results=logs, next=None)
        raise AssertionError(path)

    client._request_once = send
    return WgerWorkoutLogIngestor(
        repository=repository or PostgresDal(runtime.pool), client=client
    )


def raw_log(log_id=1, **changes):
    return dict(
        id=log_id,
        exercise=73,
        date=START.isoformat(),
        repetitions=5,
        weight="100",
        weight_unit="kg",
        session=1,
        **changes,
    )


def test_upgrade_retains_legacy_and_quarantines_all_owned_derivations(
    disposable_database_factory,
):
    dsn = disposable_database_factory("14retention")
    upgrade_database(dsn, target_revision="20260907_wger_connection_exports")
    with psycopg.connect(dsn) as conn:
        owner = conn.execute("SELECT id FROM user_profiles LIMIT 1").fetchone()[0]
        plan = conn.execute(
            "INSERT INTO training_plans(start_date,weeks,is_active,profile_id) VALUES (%s,1,false,%s) RETURNING id",
            (START, owner),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO wger_exercise(id,uuid,name) VALUES (73,%s,'Legacy') ON CONFLICT DO NOTHING",
            (CATALOG,),
        )
        conn.execute(
            "INSERT INTO wger_logs(date,exercise_id,set_number,reps,weight_kg,wger_log_id) VALUES (%s,73,1,5,NULL,'1')",
            (START,),
        )
        conn.execute(
            "INSERT INTO training_max(profile_id,lift_code,tm_kg,source,measured_at) VALUES (%s,'bench',999,'AMRAP_EPLEY',%s),(NULL,'bench',80,'LEGACY',%s)",
            (owner, START, START),
        )
        conn.execute(
            "INSERT INTO strength_test_result(profile_id,plan_id,week_number,lift_code,test_date,test_reps,test_weight_kg,e1rm_kg,tm_kg) VALUES (%s,%s,1,'bench',%s,5,999,1100,990)",
            (owner, plan, START),
        )
        before = conn.execute("SELECT * FROM wger_logs").fetchall()
    upgrade_database(dsn)
    assert inspect_database(dsn).compatible
    assert upgrade_database(dsn).pending_revisions == ()
    with psycopg.connect(dsn) as conn:
        assert conn.execute("SELECT * FROM wger_logs").fetchall() == before
        assert conn.execute(
            "SELECT count(*) FROM strength_evidence_quarantine"
        ).fetchone() == (2,)
        assert conn.execute(
            "SELECT count(*) FROM wger_evidence_sources"
        ).fetchone() == (0,)
        assert conn.execute(
            "SELECT tm_kg,source_assessment_id FROM training_max WHERE profile_id=%s",
            (owner,),
        ).fetchone() == (Decimal(999), None)
        from tests.integration.test_profile_strength_evidence_integration import (
            _SingleConnectionPoolPort,
        )

        dal = PostgresDal(_SingleConnectionPoolPort(conn))
        assert dal.get_latest_training_maxes_for_profile(owner) == {}
        with pytest.raises(psycopg.Error):
            with conn.transaction():
                conn.execute("DELETE FROM strength_evidence_quarantine")


def test_overlapping_profiles_installations_ids_sets_sessions_and_empty_windows(
    runtime,
):
    a = source(runtime, runtime.a)
    b = source(runtime, runtime.b, legacy=False, url="https://other.example/api/v2")
    query(
        runtime,
        "INSERT INTO wger_logs(date,exercise_id,set_number,reps,weight_kg,wger_log_id) VALUES (%s,73,1,5,NULL,'1') RETURNING id",
        (START,),
    )
    reconcile(runtime, a, [row(weight=None)])
    reconcile(runtime, b, [row(weight=0)])
    assert read(runtime, a).rows[0]["weight_kg"] is None
    assert read(runtime, b).rows[0]["weight_kg"] == 0
    assert query(runtime, "SELECT count(*) FROM wger_evidence_keys") == [(4,)]
    reconcile(runtime, a, [])
    assert (
        read(runtime, a).status == "empty"
    )  # absence of repetitions, never zero activity
    assert len(read(runtime, b).rows) == 1
    assert query(runtime, "SELECT count(*) FROM wger_logs") == [(1,)]
    assert query(runtime, "SELECT count(*) FROM wger_evidence_rows") == [
        (2,)
    ]  # snapshots retained


@pytest.mark.parametrize("collision", ["log", "session"])
def test_same_installation_resource_ownership_cannot_transfer(runtime, collision):
    a = source(runtime, runtime.a)
    b = source(runtime, runtime.b, legacy=False, installation=a.installation_id)
    reconcile(runtime, a, [row()])
    with pytest.raises(ConnectionUnavailable, match="another source"):
        reconcile(runtime, b, [row(log_id=1 if collision == "log" else 2)])
    assert len(read(runtime, a).rows) == 1
    assert read(runtime, b).status == "unavailable"
    assert query(runtime, "SELECT count(*) FROM wger_evidence_imports") == [(1,)]


def test_moved_logs_omissions_retries_and_old_day_uncertainty(runtime):
    a = source(runtime, runtime.a)
    reconcile(runtime, a, [row()], start=START, end=START)
    later = START + timedelta(days=8)
    reconcile(runtime, a, [row(day=later)], start=later, end=later)
    assert read(runtime, a, START, START).status == "unavailable"
    assert read(runtime, a, later, later).rows[0]["date"] == later
    omission = WgerWorkoutOmission(
        "1",
        73,
        row(day=later).performed_at,
        later,
        WgerOutcomeOmissionReason.TIME_UNSUPPORTED,
        "1",
    )
    reconcile(runtime, a, omissions=[omission], start=later, end=later)
    assert read(runtime, a, later, later).status == "unsupported"
    reconcile(runtime, a, [row(day=later)], start=later, end=later)
    reconcile(runtime, a, [row(day=later)], start=later, end=later)
    assert len(read(runtime, a, later, later).rows) == 1
    assert read(runtime, a, START, START).status == "unavailable"
    assert len(query(runtime, "SELECT * FROM wger_evidence_imports")) == 5


@pytest.mark.parametrize(
    "reason,status",
    [
        (WgerOutcomeOmissionReason.TIME_UNSUPPORTED, "unsupported"),
        (WgerOutcomeOmissionReason.REPETITIONS_MISSING, "unavailable"),
    ],
)
def test_durable_omissions_and_partial_windows(runtime, reason, status):
    a = source(runtime, runtime.a)
    omission = WgerWorkoutOmission("2", 73, row().performed_at, START, reason, "2")
    reconcile(runtime, a, omissions=[omission])
    assert read(runtime, a).status == status
    assert (
        query(runtime, "SELECT omissions FROM wger_evidence_imports")[0][0][0]["reason"]
        == reason
    )
    reconcile(runtime, a, [row()], omissions=[omission])
    assert read(runtime, a).status == "partial"
    with pytest.raises(ValueError, match="partial"):
        read(runtime, a).lift_history()


def test_fetch_failure_retains_rows_marks_window_unavailable_and_retry_isolated(
    runtime,
):
    a = source(runtime, runtime.a)
    b = source(runtime, runtime.b, legacy=False, url="https://other.example/api/v2")
    reconcile(runtime, a, [row()])
    reconcile(runtime, b, [row(weight=50)])
    failed = bound_ingestor(runtime, a, [], fail=True).ingest(
        start_date=START, end_date=END
    )
    assert not failed.success
    assert read(runtime, a).status == "unavailable" and len(read(runtime, a).rows) == 1
    assert read(runtime, b).status == "available"
    retry = bound_ingestor(runtime, a, [raw_log()]).ingest(
        start_date=START, end_date=END
    )
    assert retry.success and retry.summary.connection_id == a.id
    assert read(runtime, a).status == "available"
    assert query(runtime, "SELECT count(*) FROM wger_evidence_current") == [(2,)]


def test_validation_failure_rolls_back_window_and_uuid_mismatch_is_unavailable(runtime):
    a = source(runtime, runtime.a)
    reconcile(runtime, a, [row()])
    invalid = bound_ingestor(runtime, a, [{**raw_log(), "weight": "-1"}]).ingest(
        start_date=START, end_date=END
    )
    assert not invalid.success and len(read(runtime, a).rows) == 1
    query(
        runtime, "UPDATE wger_exercise SET uuid=%s WHERE id=73 RETURNING id", (uuid4(),)
    )
    wrong = bound_ingestor(runtime, a, [raw_log()]).ingest(
        start_date=START, end_date=END
    )
    assert not wrong.success and read(runtime, a).status == "unavailable"
    assert query(runtime, "SELECT count(*) FROM wger_evidence_rows") == [(1,)]


def test_sync_refresh_failure_preserves_owned_import_and_retry(runtime):
    a = source(runtime, runtime.a)
    dal = PostgresDal(runtime.pool)
    dal.refresh_daily_summary_range = lambda *args: (_ for _ in ()).throw(
        RuntimeError("refresh")
    )
    result = run_wger_workout_sync(
        start_date=START,
        end_date=END,
        ingestor=bound_ingestor(runtime, a, [raw_log()]),
        repository=dal,
    )
    assert not result.success and result.statuses == {
        "Wger": "ok",
        "Database": "failed",
    }
    assert result.summary.import_id is not None
    assert read(runtime, a).status == "available"


def test_managed_assessment_requires_owned_complete_evidence_and_atomic_idempotent_writes(
    runtime,
):
    a = source(runtime, runtime.a)
    b = source(runtime, runtime.b, legacy=False, url="https://other.example/api/v2")
    context = assessment(runtime, runtime.a)
    dal = PostgresDal(runtime.pool)
    query(
        runtime,
        "INSERT INTO wger_logs(date,exercise_id,set_number,reps,weight_kg) VALUES (%s,73,1,5,999) RETURNING id",
        (START,),
    )
    reconcile(runtime, b, [row(weight=900)])
    with pytest.raises(ConflictError, match="unavailable"):
        StrengthTestService(dal).evaluate_managed_test_week_and_update_tms(context)
    reconcile(runtime, a, [row(weight=100)])
    first = StrengthTestService(dal).evaluate_managed_test_week_and_update_tms(context)
    second = StrengthTestService(dal).evaluate_managed_test_week_and_update_tms(context)
    assert (
        first == second
        and first.lifts_updated == 1
        and first.evidence_status == "available"
    )
    assert dal.get_latest_training_maxes_for_profile(runtime.a) == {
        "bench": Decimal(105)
    }
    assert dal.get_latest_training_maxes_for_profile(runtime.b) == {}
    assert query(runtime, "SELECT count(*) FROM wger_strength_assessments") == [(1,)]
    assert query(
        runtime, "SELECT connection_id,remote_id FROM wger_strength_assessment_inputs"
    ) == [(a.id, 1)]
    assert query(runtime, "SELECT profile_id FROM strength_test_result") == [
        (runtime.a,)
    ]
    with pytest.raises(ValueError):
        dal.upsert_profile_training_max(
            profile_id=runtime.a,
            lift_code="bench",
            tm_kg=999,
            measured_at=END,
            source="FAKE",
        )
    with pytest.raises(ConflictError):
        StrengthTestService(dal).evaluate_managed_test_week_and_update_tms(
            replace(context, profile_id=runtime.b)
        )


def test_managed_writer_rejects_forged_inputs_and_rolls_back_all_results(runtime):
    a = source(runtime, runtime.a)
    context = assessment(runtime, runtime.a)
    reconcile(runtime, a, [row()])
    evidence = read(runtime, a)
    selected = evidence.rows[0]
    values = dict(
        plan_id=context.assessment_plan_id,
        week_number=1,
        lift_code="bench",
        test_date=START,
        test_reps=5,
        test_weight_kg=100,
        e1rm_kg=116.7,
        tm_kg=105,
        input_import_id=selected["import_id"],
        input_remote_id=1,
    )
    repo = PostgresWgerEvidenceRepository(runtime.pool)
    with pytest.raises(ValueError, match="lacks an accepted"):
        repo.save_assessment(
            evidence,
            plan_id=context.assessment_plan_id,
            week_number=1,
            results=[values, {**values, "input_remote_id": 999}],
        )
    for table in (
        "wger_strength_assessments",
        "wger_strength_assessment_inputs",
        "strength_test_result",
        "training_max",
    ):
        assert query(runtime, f"SELECT count(*) FROM {table}") == [(0,)]
    repo.save_assessment(
        evidence, plan_id=context.assessment_plan_id, week_number=1, results=[values]
    )
    assert query(runtime, "SELECT count(*) FROM training_max") == [(1,)]


def test_disconnect_defaults_inactivity_and_secondary_execution_never_redirect(runtime):
    a = source(runtime, runtime.a)
    b = source(runtime, runtime.b, legacy=False, url="https://other.example/api/v2")
    context = assessment(runtime, runtime.a)
    reconcile(runtime, a, [row()])
    query(runtime, "UPDATE user_profiles SET is_default=false RETURNING id")
    query(
        runtime,
        "UPDATE user_profiles SET is_default=true WHERE id=%s RETURNING id",
        (runtime.b,),
    )
    dal = PostgresDal(runtime.pool)
    assert (
        StrengthTestService(dal)
        .evaluate_managed_test_week_and_update_tms(context)
        .lifts_updated
        == 1
    )
    runtime.repository.disconnect(a)
    with pytest.raises(ConflictError, match="disconnected"):
        StrengthTestService(dal).evaluate_managed_test_week_and_update_tms(context)
    with pytest.raises(ConnectionUnavailable, match="Additional Wger"):
        dal.load_lift_log([73], START, END, profile_id=runtime.b)
    assert (
        not bound_ingestor(runtime, b, [])
        .ingest(start_date=START, end_date=END)
        .success
    )
    runtime.service.rotate(
        principal=connections.PRINCIPAL,
        binding=a,
        credentials=runtime.credentials.read(a),
    )
    query(
        runtime,
        "UPDATE user_profiles SET is_active=false WHERE id=%s RETURNING id",
        (runtime.a,),
    )
    with pytest.raises(ConflictError, match="inactive"):
        StrengthTestService(dal).evaluate_managed_test_week_and_update_tms(context)
    assert query(runtime, "SELECT connection_id FROM wger_evidence_current") == [
        (a.id,)
    ]


def test_source_lease_covers_ingest_and_disconnect_waits(runtime):
    a = source(runtime, runtime.a)
    entered, release = Event(), Event()
    ingestor = bound_ingestor(runtime, a, [raw_log()])
    original = ingestor._client.get_workout_logs

    def delayed(*args):
        entered.set()
        assert release.wait(10)
        return original(*args)

    ingestor._client.get_workout_logs = delayed
    with ThreadPoolExecutor(max_workers=2) as workers:
        pending = workers.submit(ingestor.ingest, start_date=START, end_date=END)
        assert entered.wait(5)
        disconnect = workers.submit(runtime.repository.disconnect, a)
        assert not disconnect.done()
        release.set()
        assert pending.result(10).success
        disconnect.result(10)
    assert len(read(runtime, a).rows) == 1


def test_fixed_import_retry_does_not_republish_superseded_window(runtime):
    a = source(runtime, runtime.a)
    key = uuid4()
    reconcile(runtime, a, [row()], import_id=key)
    reconcile(runtime, a, [])
    reconcile(runtime, a, [row()], import_id=key)
    assert read(runtime, a).status == "empty"
    assert query(runtime, "SELECT count(*) FROM wger_evidence_imports") == [(2,)]
    with pytest.raises(ConnectionUnavailable, match="retry identity"):
        reconcile(runtime, a, [row(weight=200)], import_id=key)


@pytest.mark.parametrize(
    "page", [None, {}, {"results": []}, {"results": "invalid", "next": None}]
)
def test_malformed_provider_pages_never_become_empty_evidence(runtime, page):
    a = source(runtime, runtime.a)
    reconcile(runtime, a, [row()])
    ingestor = bound_ingestor(runtime, a, [])
    ingestor._client._request_once = lambda *args, **kwargs: page
    result = ingestor.ingest(start_date=START, end_date=END)
    assert not result.success
    assert read(runtime, a).status == "unavailable"
    assert len(read(runtime, a).rows) == 1


def test_missing_credentials_and_catalog_reuse_cannot_authorize_evidence(runtime):
    a = source(runtime, runtime.a)
    reconcile(runtime, a, [row()])
    (runtime.credentials.root / f"{a.id}.json").unlink()
    assert (
        not bound_ingestor(runtime, a, [])
        .ingest(start_date=START, end_date=END)
        .success
    )
    assert len(read(runtime, a).rows) == 1
    query(
        runtime, "UPDATE wger_exercise SET uuid=%s WHERE id=73 RETURNING id", (uuid4(),)
    )
    assert read(runtime, a).status == "unavailable"


def test_scoped_lift_reader_never_unions_legacy_or_other_profiles(runtime):
    a = source(runtime, runtime.a)
    b = source(runtime, runtime.b, legacy=False, url="https://other.example/api/v2")
    reconcile(runtime, a, [row(weight=100)])
    reconcile(runtime, b, [row(weight=900)])
    query(
        runtime,
        "INSERT INTO wger_logs(date,exercise_id,set_number,reps,weight_kg) VALUES (%s,73,1,5,999) RETURNING id",
        (START,),
    )
    dal = PostgresDal(runtime.pool)
    assert (
        dal.load_lift_log([73], START, END, profile_id=runtime.a)["73"][0]["weight_kg"]
        == 100
    )
    assert dal.load_lift_log([73], START, END)["73"][0]["weight_kg"] == 999
    query(runtime, "UPDATE user_profiles SET is_default=false RETURNING id")
    query(
        runtime,
        "UPDATE user_profiles SET is_default=true WHERE id=%s RETURNING id",
        (runtime.b,),
    )
    assert (
        dal.load_lift_log([73], START, END, profile_id=runtime.a)["73"][0]["weight_kg"]
        == 100
    )


def test_calibration_uses_owned_observations_and_unknown_load_cannot_reduce_target(
    runtime,
):
    from pete_e.application.progression_service import ProgressionService

    a = source(runtime, runtime.a)
    b = source(runtime, runtime.b, legacy=False, url="https://other.example/api/v2")
    context = assessment(runtime, runtime.a)
    query(
        runtime,
        "UPDATE training_plan_workouts SET target_weight_kg=100 WHERE week_id IN (SELECT id FROM training_plan_weeks WHERE plan_id=%s) RETURNING id",
        (context.assessment_plan_id,),
    )
    from pete_e.infrastructure.equipment_repository import update_inventory

    update_inventory(
        runtime.pool,
        principal=connections.PRINCIPAL,
        profile_id=runtime.a,
        expected_revision=0,
        inventory={
            str(CATALOG): dict(kind="machine", minimum=10, maximum=200, increment=1)
        },
    )
    previous = START - timedelta(days=1)
    reconcile(runtime, a, [row(day=previous)], start=previous, end=previous)
    reconcile(runtime, b, [row(day=previous, weight=5)], start=previous, end=previous)
    dal = PostgresDal(runtime.pool)
    decision = ProgressionService(dal).calibrate_plan_week(
        context.assessment_plan_id, 1, persist=False
    )
    assert len(decision.updates) == 1 and decision.updates[0].after > 100
    applied = ProgressionService(dal).calibrate_plan_week(context.assessment_plan_id, 1)
    assert applied.persisted
    history = dal.get_plan_week_rows(context.assessment_plan_id, 1)[0]["details"][
        "load_history"
    ]
    assert history[-1]["before_kg"] == 100
    assert history[-1]["prescribed_kg"] == decision.updates[0].after
    assert history[-1]["revision"] == 1
    assert (
        dal.get_plan_week_rows(context.assessment_plan_id, 1)[0]["target_weight_kg"]
        > 100
    )
    query(
        runtime,
        "UPDATE training_plan_workouts SET target_weight_kg=100 WHERE week_id IN (SELECT id FROM training_plan_weeks WHERE plan_id=%s) RETURNING id",
        (context.assessment_plan_id,),
    )
    reconcile(
        runtime, a, [row(day=previous, weight=None)], start=previous, end=previous
    )
    decision = ProgressionService(dal).calibrate_plan_week(
        context.assessment_plan_id, 1
    )
    assert not decision.updates and not decision.persisted
    assert (
        dal.get_plan_week_rows(context.assessment_plan_id, 1)[0]["target_weight_kg"]
        == 100
    )


def test_empty_and_unsupported_assessment_do_not_write_zero_training_maxes(runtime):
    a = source(runtime, runtime.a)
    context = assessment(runtime, runtime.a)
    dal = PostgresDal(runtime.pool)
    reconcile(runtime, a, [])
    result = StrengthTestService(dal).evaluate_managed_test_week_and_update_tms(context)
    assert result.lifts_updated == 0 and result.evidence_status == "empty"
    omission = WgerWorkoutOmission(
        "2",
        73,
        row().performed_at,
        START,
        WgerOutcomeOmissionReason.TIME_UNSUPPORTED,
        "2",
    )
    reconcile(runtime, a, omissions=[omission])
    with pytest.raises(ConflictError, match="unsupported"):
        StrengthTestService(dal).evaluate_managed_test_week_and_update_tms(context)
    assert query(runtime, "SELECT count(*) FROM training_max") == [(0,)]


def test_empty_reconcile_of_overlapping_subwindow_retains_same_source_outside(runtime):
    a = source(runtime, runtime.a)
    reconcile(runtime, a, [row(1), row(2, day=END)])
    reconcile(runtime, a, [], start=START, end=START)
    assert [r["remote_id"] for r in read(runtime, a).rows] == [2]
    assert read(runtime, a, START, START).status == "empty"
    assert read(runtime, a, END, END).status == "available"


def test_paginated_partial_response_count_and_safe_retry(runtime):
    a = source(runtime, runtime.a)
    reconcile(runtime, a, [row()])
    ingestor = bound_ingestor(runtime, a, [])
    pages = iter(
        [
            {"results": [raw_log()], "count": 2, "next": "?page=2"},
            {"results": [], "count": 2, "next": None},
        ]
    )
    ingestor._client._request_once = lambda *args, **kwargs: next(pages)
    assert not ingestor.ingest(start_date=START, end_date=END).success
    assert read(runtime, a).status == "unavailable"
    assert len(read(runtime, a).rows) == 1
    retry = bound_ingestor(runtime, a, [raw_log(), raw_log(2)])
    assert retry.ingest(start_date=START, end_date=END).success
    assert len(read(runtime, a).rows) == 2


def test_secondary_dal_writes_remain_disabled_even_with_known_owned_evidence(runtime):
    a = source(runtime, runtime.a)
    b = source(runtime, runtime.b, legacy=False, url="https://other.example/api/v2")
    reconcile(runtime, b, [row()])
    context = assessment(runtime, runtime.b)
    dal = PostgresDal(runtime.pool)
    with pytest.raises(ConnectionUnavailable, match="executable immutable"):
        dal.persist_managed_strength_assessment(
            read(runtime, b),
            plan_id=context.assessment_plan_id,
            week_number=1,
            results=[],
        )
    with pytest.raises(ConnectionUnavailable, match="executable immutable"):
        dal.record_wger_import_failure(binding=b, start_date=START, end_date=END)
    assert query(runtime, "SELECT count(*) FROM wger_strength_assessments") == [(0,)]
    assert query(runtime, "SELECT connection_id FROM wger_evidence_current") == [
        (b.id,)
    ]
    assert a.id != b.id


def test_calibration_writer_checks_every_workout_owner_and_input_revision(runtime):
    from pete_e.domain.progression import WorkoutProgression

    a = source(runtime, runtime.a)
    context_a = assessment(runtime, runtime.a)
    context_b = assessment(runtime, runtime.b)
    dal = PostgresDal(runtime.pool)
    query(
        runtime, "UPDATE training_plan_workouts SET target_weight_kg=100 RETURNING id"
    )
    own = dal.get_plan_week_rows(context_a.assessment_plan_id, 1)[0]["id"]
    other = dal.get_plan_week_rows(context_b.assessment_plan_id, 1)[0]["id"]
    reconcile(runtime, a, [row()])
    evidence = read(runtime, a)
    update = WorkoutProgression(own, 73, "Bench", 100, 105)
    with pytest.raises(ConnectionUnavailable, match="target ownership"):
        dal.persist_wger_calibration(
            evidence,
            plan_id=context_a.assessment_plan_id,
            updates=[update, replace(update, workout_id=other)],
        )
    assert {
        r[0]
        for r in query(runtime, "SELECT target_weight_kg FROM training_plan_workouts")
    } == {100}
    with pytest.raises(ConnectionUnavailable, match="target value"):
        dal.persist_wger_calibration(
            evidence,
            plan_id=context_a.assessment_plan_id,
            updates=[replace(update, before=90)],
        )
    reconcile(runtime, a, [])
    with pytest.raises(ConnectionUnavailable, match="input evidence changed"):
        dal.persist_wger_calibration(
            evidence, plan_id=context_a.assessment_plan_id, updates=[update]
        )


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE wger_evidence_sources SET profile_id=999",
        "DELETE FROM wger_evidence_keys",
        "UPDATE wger_evidence_rows SET weight_kg=999",
        "DELETE FROM wger_evidence_imports",
        "UPDATE wger_evidence_current SET connection_id='00000000-0000-4000-8000-000000000099'",
    ],
)
def test_database_provenance_and_pointer_constraints(runtime, sql):
    a = source(runtime, runtime.a)
    reconcile(runtime, a, [row()])
    with pytest.raises(psycopg.Error):
        query(runtime, sql)
    assert read(runtime, a).rows[0]["weight_kg"] == 100
