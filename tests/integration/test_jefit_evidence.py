"""Synthetic observations against guarded disposable PostgreSQL."""

from copy import deepcopy
from uuid import UUID, uuid5

import psycopg
from psycopg import sql
import pytest

from pete_e.application.exceptions import NotFoundError
from pete_e.domain.command_target import target_scope
from pete_e.domain.provider_connection import ConnectionUnavailable
from pete_e.infrastructure.command_target_repository import retained_wger_import
from pete_e.infrastructure.jefit_evidence_repository import (
    PostgresJefitEvidenceRepository,
)
from pete_e.infrastructure.schema_migrations import inspect_database, upgrade_database
from tests.infrastructure.test_jefit_rest_contract import read
from tests.integration import test_jefit_connection_integration as identity
from tests.integration import test_wger_evidence_integration as history
from tests.integration import test_wger_exports_integration as exports
from tests.integration.test_profile_commands_integration import target, user

runtime = identity.runtime
pytestmark = pytest.mark.integration


def request_for(runtime, source, principal=None):
    return target(
        runtime,
        profile=source.profile_id,
        principal=principal,
        operation="jefit_evidence_offline",
        parameters={"start": "2027-01-14", "end": "2027-01-16"},
    )


def save(runtime, source, command, sessions, coverage="partial", omissions=()):
    with target_scope(command):
        return PostgresJefitEvidenceRepository(
            runtime.repository, runtime.credentials
        ).record(source, sessions=sessions, coverage=coverage, omissions=omissions)


def test_scoped_trees_edits_replay_and_unavailable(runtime):
    assert inspect_database(runtime.dsn).compatible
    api = identity.service(runtime)
    a = identity.bind(api, runtime.a)
    b = identity.bind(api, runtime.b, "702", "second")
    first = request_for(runtime, a)
    row = read("sessions.json")[0]
    receipt = save(runtime, a, first, [row, row])
    assert not receipt.completed and "completion_unverified" in receipt.omissions
    other = dict(row, user_id=702)
    save(runtime, b, request_for(runtime, b), [other])
    edit = deepcopy(row)
    edit["logs"][0]["log_sets"][1]["reps"] = 9
    new = save(runtime, a, request_for(runtime, a), [edit])
    assert receipt == save(runtime, a, first, [row])
    with pytest.raises(ConnectionUnavailable):
        save(runtime, a, first, [edit])
    for coverage in ("empty", "unavailable", "stale", "unsupported"):
        result = save(
            runtime,
            a,
            request_for(runtime, a),
            [row] if coverage == "stale" else [],
            coverage,
        )
        assert not result.completed and result.coverage == coverage
    missing = dict(row, logs=row["logs"][:-1])
    assert (
        "count_mismatch"
        in save(runtime, a, request_for(runtime, a), [missing]).omissions
    )
    assert (
        "conflicting_session"
        in save(runtime, a, request_for(runtime, a), [row, edit]).omissions
    )
    with runtime.pool.connection() as conn:
        assert conn.execute(
            "SELECT profile_id,target_id FROM jefit_current_observations ORDER BY profile_id"
        ).fetchall()[0] == (runtime.a, new.revision)
        assert conn.execute(
            "SELECT count(*) FROM jefit_current_observations"
        ).fetchone() == (2,)
        assert conn.execute(
            "SELECT count(DISTINCT log_id),count(DISTINCT exercise_ref) FROM jefit_sets WHERE target_id=%s AND set_id='51'",
            (receipt.revision,),
        ).fetchone() == (5, 5)
        for revision, reps in [(receipt.revision, 6), (new.revision, 9)]:
            assert conn.execute(
                "SELECT facts->'reps' FROM jefit_sets WHERE target_id=%s AND set_id='52'",
                (revision,),
            ).fetchone() == (reps,)
        for statement in (
            "UPDATE jefit_imports SET coverage='empty'",
            "DELETE FROM jefit_sessions",
        ):
            with pytest.raises(psycopg.errors.RaiseException), conn.transaction():
                conn.execute(statement)


def test_owner_foreign_keys_and_rollback(runtime):
    api = identity.service(runtime)
    a = identity.bind(api, runtime.a)
    b = identity.bind(api, runtime.b, "702", "second")
    command = request_for(runtime, a)
    row = read("sessions.json")[0]
    second = deepcopy(row)
    second["id"] += 1
    for log in second["logs"]:
        log["session_id"] = second["id"]
    with runtime.pool.connection() as conn:
        for owner, connection, account in [
            (runtime.b, a.id, "701"),
            (runtime.a, b.id, "702"),
            (runtime.a, a.id, "702"),
        ]:
            with pytest.raises(psycopg.errors.ForeignKeyViolation), conn.transaction():
                conn.execute(
                    """INSERT INTO jefit_imports
                (target_id,profile_id,connection_id,account_id,start_date,end_date,coverage,omissions,session_count,digest)
                VALUES (%s,%s,%s,%s,'2027-01-14','2027-01-16','partial','{}',1,'test')""",
                    (command.id, owner, connection, account),
                )
        conn.execute(
            "ALTER TABLE jefit_sessions ADD CONSTRAINT fail_second CHECK (ordinal=0)"
        )
    with pytest.raises(psycopg.errors.CheckViolation):
        save(runtime, a, command, [row, second])
    with runtime.pool.connection() as conn:
        for table in (
            "jefit_imports",
            "jefit_sessions",
            "jefit_sets",
            "jefit_current_observations",
        ):
            assert conn.execute(
                sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))
            ).fetchone() == (0,)
        conn.execute("ALTER TABLE jefit_sessions DROP CONSTRAINT fail_second")
    save(runtime, a, command, [row, second])
    assert history.query(
        runtime, "SELECT count(*) FROM jefit_sets WHERE set_id='51'"
    ) == [(10,)]


def test_import_seal_child_owner_and_readiness(runtime):
    a = identity.bind(identity.service(runtime), runtime.a)
    command = request_for(runtime, a)
    with runtime.pool.connection() as conn:
        insert = """INSERT INTO jefit_imports
            (target_id,profile_id,connection_id,account_id,start_date,end_date,coverage,omissions,session_count,digest)
            VALUES (%s,%s,%s,'701','2027-01-14','2027-01-16','partial','{}',1,'test')"""
        owner = (command.id, runtime.a, a.id)
        with pytest.raises(psycopg.errors.ForeignKeyViolation), conn.transaction():
            conn.execute(insert, owner)
            conn.execute(
                """INSERT INTO jefit_sessions
                (target_id,profile_id,connection_id,ordinal,facts,omissions)
                VALUES (%s,%s,%s,0,'{"id":1,"local_id":1,"user_id":702}','{}')""",
                owner,
            )
        with pytest.raises(
            psycopg.errors.RaiseException, match="Incomplete"
        ), conn.transaction():
            conn.execute(insert, owner)
    result = save(runtime, a, command, read("sessions.json"), omissions=("truncated",))
    assert "truncated" in result.omissions
    assert not history.query(runtime, "SELECT * FROM jefit_current_observations")
    with runtime.pool.connection() as conn:
        with pytest.raises(
            psycopg.errors.RaiseException, match="outside"
        ), conn.transaction():
            conn.execute("""INSERT INTO jefit_sessions
                (target_id,profile_id,connection_id,ordinal,facts,omissions)
                SELECT target_id,profile_id,connection_id,1,facts,omissions FROM jefit_sessions""")
        conn.execute("ALTER TABLE jefit_sessions DISABLE TRIGGER jefit_ordinal")
    assert not inspect_database(runtime.dsn).compatible


def test_source_and_retained_authority(runtime):
    a = identity.bind(identity.service(runtime), runtime.a)
    actor = user(runtime, runtime.a)
    command = request_for(runtime, a, actor)
    with pytest.raises(ValueError):
        save(
            runtime,
            a,
            command,
            read("sessions.json") + [dict(read("sessions.json")[0], user_id=702)],
        )
    with pytest.raises(ConnectionUnavailable):
        save(runtime, a, target(runtime, profile=runtime.a), [])
    save(runtime, a, command, read("sessions.json"))
    with runtime.pool.connection() as conn:
        conn.execute(
            "DELETE FROM auth_user_profiles WHERE user_id=%s", (actor.user.id,)
        )
    with pytest.raises(NotFoundError):
        save(runtime, a, command, read("sessions.json"))
    (runtime.credentials.root / f"{a.id}.json").unlink()
    with pytest.raises(ConnectionUnavailable):
        save(runtime, a, request_for(runtime, a), [], "empty")


@pytest.mark.parametrize("runtime", ["20261214_j02_connection"], indirect=True)
def test_populated_upgrade(runtime, monkeypatch):
    # Populate with the pre-fence selection policy on the old schema.
    from pete_e.infrastructure import workout_switch
    patch = monkeypatch.context()
    with patch as legacy:
        legacy.setattr(workout_switch, "load_switch", lambda cur, profile_id: None)
        before, saved, snapshot, receipt = populate_legacy(runtime)
    ledger = "SELECT revision,checksum FROM petee_schema_migrations ORDER BY position"
    prior = history.query(runtime, ledger)
    upgrade_database(runtime.dsn)
    upgrade_database(runtime.dsn)
    assert inspect_database(runtime.dsn).compatible
    assert history.query(runtime, ledger)[:len(prior)] == prior
    assert snapshot() == before and receipt() == saved
    assert not history.query(runtime, "SELECT * FROM jefit_imports")


def populate_legacy(runtime):
    source = exports.configured(runtime, runtime.a)
    engine = exports.engine(runtime, source, exports.WgerServer())
    exports.submit(engine, exports.plan(runtime, runtime.a), key="retained")
    command = target(runtime, profile=runtime.a, operation="sync")
    key = uuid5(UUID(command.id), f"wger:{source.id}:{history.START}:{history.END}")
    with runtime.pool.connection() as conn:
        conn.execute(
            "INSERT INTO wger_exercise(id,uuid,name) VALUES (73,%s,'Synthetic')",
            (history.CATALOG,),
        )
    history.reconcile(runtime, source, [history.row()], import_id=key)

    def receipt():
        return retained_wger_import(
            runtime.pool, source, key, history.START, history.END
        )

    def snapshot():
        with runtime.pool.connection() as conn:
            return {
                name: conn.execute(
                    sql.SQL("SELECT * FROM {} t ORDER BY to_jsonb(t)").format(
                        sql.Identifier(name)
                    )
                ).fetchall()
                for name in (
                    "provider_connections",
                    "profile_command_targets",
                    "wger_export_intents",
                    "wger_export_operations",
                    "wger_export_objects",
                    "wger_export_weeks",
                    "wger_evidence_imports",
                    "wger_evidence_rows",
                    "wger_evidence_days",
                    "wger_evidence_current",
                )
            }

    before = snapshot()
    saved = receipt()
    assert all(before.values()) and saved
    return before, saved, snapshot, receipt


def test_report_withholds_both_audit_pointer_and_later_attempt(runtime):
    from pete_e.application.api_services import MetricsService
    from pete_e.application.profile_service import ProfileService
    from pete_e.infrastructure.postgres_dal import PostgresDal
    from pete_e.infrastructure.profile_repository import PostgresProfileRepository
    from tests.integration.test_jefit_import import command, Harness, page

    source = identity.bind(identity.service(runtime), runtime.a)
    actor = user(runtime, runtime.a)
    profiles = PostgresProfileRepository(runtime.pool)
    metrics = MetricsService(
        PostgresDal(runtime.pool), profile_service=ProfileService(profiles)
    )

    def report():
        return metrics.recent_workouts(7, "2027-01-16", principal=actor)[
            "completed_history"
        ]

    before = report()
    assert before["status"] == "unavailable" and before["workout_count"] is None
    row = read("sessions.json")[0]
    receipt = save(runtime, source, request_for(runtime, source), [row])
    with runtime.pool.connection() as conn:
        assert conn.execute(
            "SELECT target_id FROM jefit_current_observations"
        ).fetchone() == (receipt.revision,)
    assert report() == before
    attempt = command(runtime, Harness(page()))(profile_id=runtime.a)
    assert attempt.coverage == "empty"
    assert report() == before
    with pytest.raises(NotFoundError):
        metrics.recent_workouts(
            principal=actor, profile_slug=profiles.get_profile_by_id(runtime.b).slug
        )
