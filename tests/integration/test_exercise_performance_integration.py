from datetime import date
from uuid import UUID

import psycopg
from psycopg_pool import ConnectionPool
import pytest

from pete_e.domain.exercise_performance import ExercisePerformance
from pete_e.infrastructure.postgres_dal import PostgresDal
from pete_e.infrastructure.schema_migrations import inspect_database, upgrade_database


pytestmark = pytest.mark.integration
CATALOG_UUID = UUID("aabade91-a242-4c73-b6da-6ff6fd7ecd02")
OTHER_UUID = UUID("ccbd9f0e-021d-41a4-9bfe-ac6623896d02")


def test_upgrade_retains_catalog_programming_plans_and_logs_without_inferred_rules(
    disposable_database_factory,
):
    dsn = disposable_database_factory("w02retained")
    upgrade_database(dsn, target_revision="20260906_profile_scope_structured_running")
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "INSERT INTO wger_exercise (id, uuid, name) VALUES (615, %s, 'Plank each side')",
            (CATALOG_UUID,),
        )
        conn.execute(
            "INSERT INTO exercise_programming_metadata (exercise_id, difficulty, metadata_source) VALUES (615, 7, 'operator')"
        )
        plan_id = conn.execute(
            "INSERT INTO training_plans (start_date, weeks, is_active) VALUES ('2026-09-01', 1, false) RETURNING id"
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO wger_logs (date, exercise_id, set_number, reps, weight_kg) VALUES ('2026-09-01', 615, 1, 10, 0)"
        )
        before = conn.execute("SELECT * FROM wger_logs").fetchall()
    upgrade_database(dsn)
    assert inspect_database(dsn).compatible
    assert upgrade_database(dsn).compatible
    with ConnectionPool(dsn, min_size=1, max_size=1) as pool:
        dal = PostgresDal(pool)
        metadata = dal.get_exercise_performance_metadata([615])[615]
        assert metadata == ExercisePerformance(CATALOG_UUID)
        dal.seed_exercise_performance_metadata()
        dal.seed_exercise_performance_metadata()
    with psycopg.connect(dsn) as conn:
        assert conn.execute("SELECT * FROM wger_logs").fetchall() == before
        assert conn.execute(
            "SELECT difficulty, metadata_source FROM exercise_programming_metadata WHERE exercise_id=615"
        ).fetchone() == (7, "operator")
        assert conn.execute(
            "SELECT start_date, profile_id FROM training_plans WHERE id=%s", (plan_id,)
        ).fetchone() == (date(2026, 9, 1), None)
        assert conn.execute(
            "SELECT count(*) FROM exercise_performance_metadata"
        ).fetchone() == (1,)


def test_uuid_lookup_catalog_refresh_and_idempotent_seeding_preserve_reviewed_rules(
    disposable_database_factory,
):
    dsn = disposable_database_factory("w02catalog")
    upgrade_database(dsn)
    reviewed = ExercisePerformance(
        CATALOG_UUID,
        "weighted_repetitions",
        "repetitions",
        "kg",
        "unilateral",
        "per_side",
        "operator review",
    )
    with ConnectionPool(dsn, min_size=1, max_size=1) as pool:
        dal = PostgresDal(pool)
        # Rules can be curated before catalog import and survive catalog removal.
        dal.save_exercise_performance_metadata(reviewed)
        dal.save_exercise_performance_metadata(reviewed)
        assert dal.get_exercise_performance_metadata([81]) == {}
        assert dal.get_exercise_performance_metadata([]) == {}

        def restore_catalog(rows):
            with pool.connection() as conn:
                for row in rows:
                    conn.execute("""INSERT INTO wger_exercise(id,uuid,name) VALUES (%(id)s,%(uuid)s,%(name)s)
                        ON CONFLICT(id) DO UPDATE SET name=EXCLUDED.name""",row)

        def catalog_row(exercise_id, exercise_uuid, name):
            return dict(
                id=exercise_id,
                uuid=exercise_uuid,
                name=name,
                description="",
                category_id=None,
                equipment_ids=[],
                primary_muscle_ids=[],
                secondary_muscle_ids=[],
            )

        restore_catalog(
            [
                catalog_row(81, CATALOG_UUID, "Same display name"),
                catalog_row(82, OTHER_UUID, "Same display name"),
            ]
        )
        # Missing rule for a known exercise is unknown even before seeding.
        assert dal.get_exercise_performance_metadata([82])[82] == ExercisePerformance(
            OTHER_UUID
        )
        for _ in range(2):
            dal.seed_exercise_performance_metadata()
        assert dal.get_exercise_performance_metadata([81, 82, 999]) == {
            81: reviewed,
            82: ExercisePerformance(OTHER_UUID),
        }
        restore_catalog(
            [catalog_row(81, CATALOG_UUID, "Renamed translation")]
        )
        dal.seed_exercise_performance_metadata()
        assert dal.get_exercise_performance_metadata([81])[81] == reviewed
        # Simulate replacement of the local mapping, not an authorized server switch.
        with pool.connection() as conn:
            conn.execute("DELETE FROM wger_exercise WHERE id IN (81, 82)")
        restore_catalog(
            [
                catalog_row(981, CATALOG_UUID, "Third translation"),
                catalog_row(81, OTHER_UUID, "Same display name"),
            ]
        )
        dal.seed_exercise_performance_metadata()
        assert dal.get_exercise_performance_metadata([81, 981]) == {
            81: ExercisePerformance(OTHER_UUID),
            981: reviewed,
        }
        with pool.connection() as conn:
            assert conn.execute(
                "SELECT count(*) FROM exercise_performance_metadata"
            ).fetchone() == (2,)


@pytest.mark.parametrize(
    "kind,unit,load,laterality,reps",
    [
        ("weighted_repetitions", "repetitions", "kg", "bilateral", "total"),
        ("bodyweight_repetitions", "repetitions", "kg", "unilateral", "per_side"),
        ("weighted_repetitions", "repetitions", "kg", "alternating", "total"),
        ("duration_hold", "seconds", "none", "unilateral", "not_applicable"),
        ("weighted_hold", "seconds", "kg", "bilateral", "not_applicable"),
        ("time_activity", "seconds", "none", "unknown", "not_applicable"),
    ],
)
def test_metadata_shapes_roundtrip_with_real_postgres(
    postgres_connection, kind, unit, load, laterality, reps
):
    with postgres_connection.transaction(force_rollback=True):
        postgres_connection.execute(
            "INSERT INTO exercise_performance_metadata (exercise_uuid, kind, performance_unit, load_unit, laterality, repetition_interpretation) VALUES (%s,%s,%s,%s,%s,%s)",
            (CATALOG_UUID, kind, unit, load, laterality, reps),
        )
        row = postgres_connection.execute(
            "SELECT kind, performance_unit, load_unit, laterality, repetition_interpretation FROM exercise_performance_metadata WHERE exercise_uuid=%s",
            (CATALOG_UUID,),
        ).fetchone()
        assert row == (kind, unit, load, laterality, reps)
    assert postgres_connection.execute(
        "SELECT count(*) FROM exercise_performance_metadata WHERE exercise_uuid=%s",
        (CATALOG_UUID,),
    ).fetchone() == (0,)


@pytest.mark.parametrize(
    "kind,unit,load,laterality,reps",
    [
        ("distance", "metres", "none", "unknown", "not_applicable"),
        ("unknown", "repetitions", "kg", "bilateral", "total"),
        ("weighted_repetitions", "repetitions", "lb", "bilateral", "total"),
        ("weighted_repetitions", "repetitions", "kg", "bilateral", "per_side"),
        ("weighted_repetitions", "repetitions", "kg", "unknown", "total"),
        ("weighted_hold", "seconds", "none", "bilateral", "not_applicable"),
        ("duration_hold", "minutes", "none", "bilateral", "not_applicable"),
        ("duration_hold", "seconds", "none", "left", "not_applicable"),
        ("time_activity", "seconds", "none", "unknown", "total"),
    ],
)
def test_database_rejects_incoherent_metadata_even_without_domain_validation(
    postgres_connection, kind, unit, load, laterality, reps
):
    with pytest.raises(psycopg.errors.CheckViolation), postgres_connection.transaction(
        force_rollback=True
    ):
        postgres_connection.execute(
            "INSERT INTO exercise_performance_metadata (exercise_uuid, kind, performance_unit, load_unit, laterality, repetition_interpretation) VALUES (%s,%s,%s,%s,%s,%s)",
            (CATALOG_UUID, kind, unit, load, laterality, reps),
        )
