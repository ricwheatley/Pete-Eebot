"""Real PostgreSQL characterization for atomic full-plan persistence."""

from __future__ import annotations

from datetime import date, time
from decimal import Decimal
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg_pool import ConnectionPool
from psycopg.types.json import Json
import pytest

from pete_e.infrastructure.postgres_dal import PostgresDal


pytestmark = pytest.mark.integration

EXERCISE_ID = 990_073


def _pool(dsn: str) -> ConnectionPool:
    return ConnectionPool(conninfo=dsn, min_size=1, max_size=2, open=True)


def _clear_plans(dsn: str) -> None:
    with psycopg.connect(dsn, autocommit=True) as connection:
        connection.execute("DELETE FROM training_plans")


def _seed_exercise(dsn: str) -> None:
    with psycopg.connect(dsn, autocommit=True) as connection:
        connection.execute(
            """
            INSERT INTO wger_exercise (id, uuid, name, is_main_lift)
            VALUES (%s, %s, %s, false)
            ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name
            """,
            (EXERCISE_ID, uuid4(), "Plan persistence integration lift"),
        )


def _seed_active_plan(dsn: str) -> int:
    _clear_plans(dsn)
    with psycopg.connect(dsn, autocommit=True) as connection:
        row = connection.execute(
            """
            INSERT INTO training_plans (start_date, weeks, is_active, metadata)
            VALUES (%s, 1, true, %s)
            RETURNING id
            """,
            (date(2026, 8, 24), Json({"marker": "previous-active"})),
        ).fetchone()
    assert row is not None
    return int(row[0])


def _seed_profile(dsn: str, label: str) -> int:
    slug = f"plan-{label}-{uuid4().hex[:12]}"
    with psycopg.connect(dsn, autocommit=True) as connection:
        return int(
            connection.execute(
                """
                INSERT INTO user_profiles (slug, display_name, is_default)
                VALUES (%s, %s, false)
                RETURNING id
                """,
                (slug, f"Plan {label}"),
            ).fetchone()[0]
        )


def _minimal_plan(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "start_date": date(2026, 8, 31),
        "weeks": 1,
        "plan_weeks": [{"week_number": 1, "workouts": []}],
    }
    payload.update(overrides)
    return payload


def _named_plan(name: str) -> dict[str, object]:
    return _minimal_plan(
        plan_weeks=[
            {
                "week_number": 1,
                "workouts": [
                    {
                        "day_of_week": 1,
                        "exercise_id": None,
                        "sets": 0,
                        "reps": 0,
                        "comment": name,
                        "details": {"display_name": name},
                    }
                ],
            }
        ]
    )


def _assert_only_previous_plan_remains(dsn: str, previous_plan_id: int) -> None:
    with psycopg.connect(dsn) as connection:
        plans = connection.execute(
            "SELECT id, is_active FROM training_plans ORDER BY id"
        ).fetchall()
        week_count = connection.execute(
            "SELECT count(*) FROM training_plan_weeks"
        ).fetchone()
        workout_count = connection.execute(
            "SELECT count(*) FROM training_plan_workouts"
        ).fetchone()

    assert plans == [(previous_plan_id, True)]
    assert week_count == (0,)
    assert workout_count == (0,)


def test_full_plan_rows_order_json_baselines_and_sequential_activation(
    postgres_test_dsn: str,
) -> None:
    _clear_plans(postgres_test_dsn)
    _seed_exercise(postgres_test_dsn)
    pool = _pool(postgres_test_dsn)
    dal = PostgresDal(pool=pool)
    metadata = {
        "source": "real-postgres-characterization",
        "trace": {"stages": ["mapped", "persisted"]},
    }
    strength_details = {
        "display_name": "Tempo squat",
        "prescription": {"tempo": "3-1-1"},
    }
    cardio_details = {
        "display_name": "Easy run",
        "distance_km": 8.5,
    }
    comment_details = {
        "display_name": "Recovery review",
        "notes": ["sleep", "mobility"],
    }
    first_payload = {
        "start_date": date(2026, 8, 31),
        "weeks": "fallback-to-list-length",
        "metadata": metadata,
        "plan_weeks": [
            {"week_number": "2", "is_test": True, "workouts": []},
            {
                "week_number": "10",
                "workouts": [
                    {
                        "day_of_week": "2",
                        "exercise_id": str(EXERCISE_ID),
                        "sets": "5",
                        "reps": "3",
                        "rir": 2.5,
                        "rir_cue": 1.5,
                        "percent_1rm": Decimal("80.25"),
                        "target_weight_kg": Decimal("92.50"),
                        "scheduled_time": "07:05:06",
                        "slot": "22:00:00",
                        "is_cardio": False,
                        "comment": "strength",
                        "optional": "false",
                        "recovery_focused": 0,
                        "details": strength_details,
                        "programmed_difficulty": "4",
                    },
                    {
                        "day_of_week": True,
                        "exercise_id": None,
                        "sets": 1,
                        "reps": 1,
                        "scheduled_time": "invalid",
                        "slot": "18:30",
                        "is_cardio": True,
                        "comment": "cardio",
                        "optional": False,
                        "recovery_focused": True,
                        "details": cardio_details,
                    },
                    {
                        "day_of_week": 7,
                        "exercise_id": None,
                        "sets": 0,
                        "reps": 0,
                        "rir": None,
                        "rir_cue": 3,
                        "is_cardio": False,
                        "comment": "comment only",
                        "details": comment_details,
                    },
                ],
            },
        ],
    }

    try:
        first_plan_id = dal.save_full_plan(first_payload)

        with psycopg.connect(postgres_test_dsn) as connection:
            plan_row = connection.execute(
                """
                SELECT start_date, weeks, is_active, metadata
                FROM training_plans
                WHERE id = %s
                """,
                (first_plan_id,),
            ).fetchone()
            week_rows = connection.execute(
                """
                SELECT id, week_number, is_test
                FROM training_plan_weeks
                WHERE plan_id = %s
                ORDER BY id
                """,
                (first_plan_id,),
            ).fetchall()
            workout_rows = connection.execute(
                """
                SELECT
                    week_id,
                    day_of_week,
                    exercise_id,
                    sets,
                    baseline_sets,
                    reps,
                    rir,
                    baseline_rir,
                    percent_1rm,
                    target_weight_kg,
                    rir_cue,
                    scheduled_time,
                    is_cardio,
                    comment,
                    optional,
                    recovery_focused,
                    details,
                    programmed_difficulty
                FROM training_plan_workouts
                ORDER BY id
                """
            ).fetchall()

        assert isinstance(first_plan_id, int)
        assert plan_row == (date(2026, 8, 31), 2, True, metadata)
        assert [(row[1], row[2]) for row in week_rows] == [(10, False), (2, True)]
        week_ten_id = week_rows[0][0]
        assert workout_rows == [
            (
                week_ten_id,
                2,
                EXERCISE_ID,
                5,
                5,
                3,
                2.5,
                2.5,
                Decimal("80.25"),
                Decimal("92.50"),
                Decimal("1.5"),
                time(7, 5, 6),
                False,
                "strength",
                True,
                False,
                strength_details,
                4,
            ),
            (
                week_ten_id,
                1,
                None,
                1,
                1,
                1,
                None,
                None,
                None,
                None,
                None,
                time(18, 30),
                True,
                "cardio",
                False,
                True,
                cardio_details,
                None,
            ),
            (
                week_ten_id,
                7,
                None,
                0,
                0,
                0,
                None,
                None,
                None,
                None,
                Decimal("3.0"),
                None,
                False,
                "comment only",
                False,
                False,
                comment_details,
                None,
            ),
        ]

        second_plan_id = dal.save_full_plan(_minimal_plan(start_date=date(2026, 9, 7)))
        with psycopg.connect(postgres_test_dsn) as connection:
            activation_rows = connection.execute(
                "SELECT id, is_active FROM training_plans ORDER BY id"
            ).fetchall()
            active_count = connection.execute(
                "SELECT count(*) FROM training_plans WHERE is_active"
            ).fetchone()

        assert activation_rows == [
            (first_plan_id, False),
            (second_plan_id, True),
        ]
        assert active_count == (1,)
    finally:
        pool.close()
        _clear_plans(postgres_test_dsn)


def test_plan_insert_failure_restores_the_previous_active_plan(
    postgres_test_dsn: str,
) -> None:
    previous_plan_id = _seed_active_plan(postgres_test_dsn)
    pool = _pool(postgres_test_dsn)
    dal = PostgresDal(pool=pool)
    try:
        with pytest.raises(psycopg.errors.InvalidDatetimeFormat):
            dal.save_full_plan(_minimal_plan(start_date="not-a-date"))
    finally:
        pool.close()

    _assert_only_previous_plan_remains(postgres_test_dsn, previous_plan_id)
    _clear_plans(postgres_test_dsn)


def test_week_insert_failure_restores_the_previous_active_plan(
    postgres_test_dsn: str,
) -> None:
    previous_plan_id = _seed_active_plan(postgres_test_dsn)
    with psycopg.connect(postgres_test_dsn, autocommit=True) as connection:
        connection.execute(
            """
            CREATE FUNCTION fail_plan_week_insert()
            RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                RAISE EXCEPTION 'injected plan week failure';
            END
            $$
            """
        )
        connection.execute(
            """
            CREATE TRIGGER test_fail_plan_week_insert
            BEFORE INSERT ON training_plan_weeks
            FOR EACH ROW EXECUTE FUNCTION fail_plan_week_insert()
            """
        )

    pool = _pool(postgres_test_dsn)
    dal = PostgresDal(pool=pool)
    try:
        with pytest.raises(
            psycopg.errors.RaiseException,
            match="injected plan week failure",
        ):
            dal.save_full_plan(_minimal_plan())
    finally:
        pool.close()
        with psycopg.connect(postgres_test_dsn, autocommit=True) as connection:
            connection.execute(
                "DROP TRIGGER test_fail_plan_week_insert ON training_plan_weeks"
            )
            connection.execute("DROP FUNCTION fail_plan_week_insert()")

    _assert_only_previous_plan_remains(postgres_test_dsn, previous_plan_id)
    _clear_plans(postgres_test_dsn)


@pytest.mark.parametrize(
    ("workout", "error_type"),
    [
        (
            {
                "day_of_week": 1,
                "exercise_id": 2_147_000_000,
                "sets": 1,
                "reps": 1,
            },
            psycopg.errors.ForeignKeyViolation,
        ),
        (
            {
                "day_of_week": 1,
                "exercise_id": None,
                "sets": 1,
                "reps": 1,
                "programmed_difficulty": 11,
            },
            psycopg.errors.CheckViolation,
        ),
        (
            {
                "day_of_week": 1,
                "exercise_id": None,
                "sets": 1,
                "reps": 1,
                "details": object(),
            },
            TypeError,
        ),
    ],
)
def test_workout_fk_constraint_and_json_failures_leave_no_partial_rows(
    postgres_test_dsn: str,
    workout: dict[str, object],
    error_type: type[Exception],
) -> None:
    previous_plan_id = _seed_active_plan(postgres_test_dsn)
    pool = _pool(postgres_test_dsn)
    dal = PostgresDal(pool=pool)
    try:
        with pytest.raises(error_type):
            dal.save_full_plan(
                _minimal_plan(plan_weeks=[{"week_number": 1, "workouts": [workout]}])
            )
    finally:
        pool.close()

    _assert_only_previous_plan_remains(postgres_test_dsn, previous_plan_id)
    _clear_plans(postgres_test_dsn)


def test_deferred_commit_failure_rolls_back_the_active_plan_transition(
    postgres_test_dsn: str,
) -> None:
    previous_plan_id = _seed_active_plan(postgres_test_dsn)
    with psycopg.connect(postgres_test_dsn, autocommit=True) as connection:
        connection.execute(
            """
            CREATE FUNCTION fail_marked_plan_at_commit()
            RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF NEW.metadata ->> 'fail_commit' = 'true' THEN
                    RAISE EXCEPTION 'injected plan commit failure';
                END IF;
                RETURN NEW;
            END
            $$
            """
        )
        connection.execute(
            """
            CREATE CONSTRAINT TRIGGER test_fail_marked_plan_at_commit
            AFTER INSERT ON training_plans
            DEFERRABLE INITIALLY DEFERRED
            FOR EACH ROW EXECUTE FUNCTION fail_marked_plan_at_commit()
            """
        )

    pool = _pool(postgres_test_dsn)
    dal = PostgresDal(pool=pool)
    try:
        with pytest.raises(
            psycopg.errors.RaiseException,
            match="injected plan commit failure",
        ):
            dal.save_full_plan(_minimal_plan(metadata={"fail_commit": True}))
    finally:
        pool.close()
        with psycopg.connect(postgres_test_dsn, autocommit=True) as connection:
            connection.execute(
                "DROP TRIGGER test_fail_marked_plan_at_commit ON training_plans"
            )
            connection.execute("DROP FUNCTION fail_marked_plan_at_commit()")

    _assert_only_previous_plan_remains(postgres_test_dsn, previous_plan_id)
    _clear_plans(postgres_test_dsn)


def test_profile_and_legacy_saves_replace_only_their_own_active_lane(
    postgres_test_dsn: str,
) -> None:
    _clear_plans(postgres_test_dsn)
    profile_a = _seed_profile(postgres_test_dsn, "lane-a")
    profile_b = _seed_profile(postgres_test_dsn, "lane-b")
    pool = _pool(postgres_test_dsn)
    dal = PostgresDal(pool=pool)
    try:
        legacy_first = dal.save_full_plan(_minimal_plan())
        profile_a_first = dal.save_full_plan_for_profile(profile_a, _minimal_plan())
        profile_b_plan = dal.save_full_plan_for_profile(profile_b, _minimal_plan())
        legacy_second = dal.save_full_plan(_minimal_plan(start_date=date(2026, 9, 7)))
        profile_a_second = dal.save_full_plan_for_profile(
            profile_a,
            _minimal_plan(start_date=date(2026, 9, 7)),
        )

        with psycopg.connect(postgres_test_dsn) as connection:
            rows = connection.execute(
                """
                SELECT id, profile_id, is_active
                FROM training_plans
                WHERE id = ANY(%s)
                ORDER BY id
                """,
                (
                    [
                        legacy_first,
                        profile_a_first,
                        profile_b_plan,
                        legacy_second,
                        profile_a_second,
                    ],
                ),
            ).fetchall()

        assert rows == [
            (legacy_first, None, False),
            (profile_a_first, profile_a, False),
            (profile_b_plan, profile_b, True),
            (legacy_second, None, True),
            (profile_a_second, profile_a, True),
        ]

        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            dal.save_full_plan_for_profile(999_999_999, _minimal_plan())
        with psycopg.connect(postgres_test_dsn) as connection:
            assert connection.execute(
                "SELECT is_active FROM training_plans WHERE id = %s",
                (profile_a_second,),
            ).fetchone() == (True,)
    finally:
        pool.close()
        with psycopg.connect(postgres_test_dsn, autocommit=True) as connection:
            connection.execute(
                "DELETE FROM user_profiles WHERE id IN (%s, %s)",
                (profile_a, profile_b),
            )
        _clear_plans(postgres_test_dsn)


def test_profile_reads_never_mix_active_plan_lanes(
    postgres_test_dsn: str,
) -> None:
    _clear_plans(postgres_test_dsn)
    profile_a = _seed_profile(postgres_test_dsn, "read-a")
    profile_b = _seed_profile(postgres_test_dsn, "read-b")
    profile_without_plan = _seed_profile(postgres_test_dsn, "read-fallback")
    pool = _pool(postgres_test_dsn)
    dal = PostgresDal(pool=pool)
    try:
        legacy_plan = dal.save_full_plan(_named_plan("Legacy session"))
        profile_a_plan = dal.save_full_plan_for_profile(
            profile_a,
            _named_plan("Profile A session"),
        )
        profile_b_plan = dal.save_full_plan_for_profile(
            profile_b,
            _named_plan("Profile B session"),
        )

        assert dal.get_active_plan()["id"] == legacy_plan
        assert dal.get_active_plan_for_profile(profile_a)["id"] == profile_a_plan
        assert dal.get_active_plan_for_profile(profile_b)["id"] == profile_b_plan
        assert dal.get_active_plan_for_profile(profile_without_plan) is None
        assert dal.get_effective_active_plan_for_profile(profile_without_plan) is None

        day = date(2026, 8, 31)
        legacy_columns, legacy_rows = dal.get_plan_for_day(day)
        profile_columns, profile_rows = dal.get_plan_for_day_for_profile(
            profile_a,
            day,
        )
        fallback_columns, fallback_rows = dal.get_plan_for_day_for_profile(
            profile_without_plan,
            day,
        )
        assert legacy_columns == profile_columns
        assert fallback_columns == []
        assert [row[2] for row in legacy_rows] == ["Legacy session"]
        assert [row[2] for row in profile_rows] == ["Profile A session"]
        assert fallback_rows == []
        assert dal.get_plan_for_week_for_profile(profile_without_plan, day) == ([], [])

        _columns, week_rows = dal.get_plan_for_week_for_profile(profile_b, day)
        assert [row[3] for row in week_rows] == ["Profile B session"]
        assert dal.get_plan_week_reference(day)["plan_id"] == legacy_plan
        assert (
            dal.get_plan_week_reference_for_profile(profile_a, day)["plan_id"]
            == profile_a_plan
        )
        assert (
            dal.get_plan_week_reference_for_profile(profile_without_plan, day) is None
        )
        assert dal.find_plan_by_start_date(day)["id"] == legacy_plan
        assert (
            dal.find_plan_by_start_date_for_profile(profile_without_plan, day) is None
        )

        # A mixed batch cannot partially change either lane on failure or retry.
        legacy_row = dal.get_plan_week_rows(legacy_plan, 1)[0]
        owned_row = dal.get_plan_week_rows(profile_a_plan, 1)[0]
        for _ in range(2):
            with pytest.raises(ValueError, match="legacy plans"):
                dal.update_workout_targets(
                    [
                        {"workout_id": row["id"], "target_weight_kg": 25}
                        for row in (legacy_row, owned_row)
                    ]
                )
            for plan, row in ((legacy_plan, legacy_row), (profile_a_plan, owned_row)):
                assert (
                    dal.get_plan_week_rows(plan, 1)[0]["target_weight_kg"]
                    == row["target_weight_kg"]
                )

        assert (
            dal.find_plan_by_start_date_for_profile(profile_a, day)["id"]
            == profile_a_plan
        )
    finally:
        pool.close()
        with psycopg.connect(postgres_test_dsn, autocommit=True) as connection:
            connection.execute(
                "DELETE FROM user_profiles WHERE id IN (%s, %s, %s)",
                (profile_a, profile_b, profile_without_plan),
            )
        _clear_plans(postgres_test_dsn)


def test_profile_authorized_trace_reads_enforce_persisted_owner_and_legacy_policy(
    postgres_test_dsn: str,
) -> None:
    _clear_plans(postgres_test_dsn)
    profile_a = _seed_profile(postgres_test_dsn, "trace-a")
    profile_b = _seed_profile(postgres_test_dsn, "trace-b")
    fallback_profile = _seed_profile(postgres_test_dsn, "trace-fallback")
    pool = _pool(postgres_test_dsn)
    dal = PostgresDal(pool=pool)
    try:
        inactive_legacy = dal.save_full_plan(
            _minimal_plan(
                metadata={"plan_decision_trace": {"1": [{"stage": "inactive-legacy"}]}}
            )
        )
        active_legacy = dal.save_full_plan(
            _minimal_plan(
                start_date=date(2026, 9, 7),
                metadata={"plan_decision_trace": {"1": [{"stage": "active-legacy"}]}},
            )
        )
        historical_a = dal.save_full_plan_for_profile(
            profile_a,
            _minimal_plan(metadata={}),
        )
        active_a = dal.save_full_plan_for_profile(
            profile_a,
            _minimal_plan(
                start_date=date(2026, 9, 7),
                metadata={"plan_decision_trace": {"1": [{"stage": "profile-a"}]}},
            ),
        )
        active_b = dal.save_full_plan_for_profile(
            profile_b,
            _minimal_plan(
                metadata={
                    "profile_id": profile_a,
                    "plan_decision_trace": {"1": [{"stage": "profile-b"}]},
                }
            ),
        )

        assert dal.get_plan_decision_trace_for_profile(profile_a, active_a, 1) == [
            {"stage": "profile-a"}
        ]
        assert dal.get_plan_decision_trace_for_profile(profile_a, historical_a, 1) == []
        assert dal.get_plan_decision_trace_for_profile(profile_a, active_b, 1) is None
        assert (
            dal.get_plan_decision_trace_for_profile(profile_a, 999_999_999, 1) is None
        )
        assert (
            dal.get_plan_decision_trace_for_profile(profile_a, active_legacy, 1) is None
        )
        assert (
            dal.get_plan_decision_trace_for_profile(
                fallback_profile, inactive_legacy, 1
            )
            is None
        )
        assert (
            dal.get_plan_decision_trace_for_profile(fallback_profile, active_legacy, 1)
            is None
        )
        assert dal.get_plan_decision_trace_for_profile(None, inactive_legacy, 1) is None
        assert dal.get_plan_decision_trace_for_profile(None, active_legacy, 1) == [
            {"stage": "active-legacy"}
        ]

        with psycopg.connect(postgres_test_dsn, autocommit=True) as connection:
            connection.execute(
                """
                INSERT INTO strength_programme_episodes (
                    profile_id, template_key, template_version, start_date
                ) VALUES (%s, 'pete-531-strength', 1, %s)
                """,
                (fallback_profile, date(2026, 9, 7)),
            )

        assert (
            dal.get_plan_decision_trace_for_profile(
                fallback_profile,
                active_legacy,
                1,
            )
            is None
        )
        assert dal.get_plan_decision_trace(active_b, 1) == [{"stage": "profile-b"}]
    finally:
        pool.close()
        with psycopg.connect(postgres_test_dsn, autocommit=True) as connection:
            connection.execute(
                "DELETE FROM user_profiles WHERE id IN (%s, %s, %s)",
                (profile_a, profile_b, fallback_profile),
            )
        _clear_plans(postgres_test_dsn)


def test_migrated_schema_supports_plan_save_through_a_dml_only_role(
    postgres_test_dsn: str,
) -> None:
    _clear_plans(postgres_test_dsn)
    role_name = f"pete_plan_dml_{uuid4().hex[:12]}"
    password = f"test-{uuid4().hex}"
    database_name = str(
        psycopg.conninfo.conninfo_to_dict(postgres_test_dsn).get("dbname") or ""
    )
    role_dsn = psycopg.conninfo.make_conninfo(
        postgres_test_dsn,
        user=role_name,
        password=password,
    )

    with psycopg.connect(postgres_test_dsn, autocommit=True) as connection:
        connection.execute(
            sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                sql.Identifier(role_name),
                sql.Literal(password),
            )
        )
        connection.execute(
            sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                sql.Identifier(database_name),
                sql.Identifier(role_name),
            )
        )
        connection.execute(
            sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(
                sql.Identifier(role_name)
            )
        )
        connection.execute(
            sql.SQL(
                "GRANT SELECT, INSERT, UPDATE ON "
                "training_plans, training_plan_weeks, training_plan_workouts TO {}"
            ).format(sql.Identifier(role_name))
        )
        connection.execute(
            sql.SQL(
                "GRANT USAGE, SELECT ON SEQUENCE "
                "training_plans_id_seq, training_plan_weeks_id_seq, "
                "training_plan_workouts_id_seq TO {}"
            ).format(sql.Identifier(role_name))
        )
        assert connection.execute(
            "SELECT has_schema_privilege(%s, 'public', 'CREATE')",
            (role_name,),
        ).fetchone() == (False,)

    pool = _pool(role_dsn)
    dal = PostgresDal(pool=pool)
    try:
        plan_id = dal.save_full_plan(_minimal_plan())
        with psycopg.connect(role_dsn) as connection:
            persisted = connection.execute(
                "SELECT start_date, weeks, is_active FROM training_plans WHERE id = %s",
                (plan_id,),
            ).fetchone()
        assert persisted == (date(2026, 8, 31), 1, True)
    finally:
        pool.close()
        with psycopg.connect(postgres_test_dsn, autocommit=True) as connection:
            connection.execute(
                sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role_name))
            )
            connection.execute(
                sql.SQL("DROP ROLE {}").format(sql.Identifier(role_name))
            )
        _clear_plans(postgres_test_dsn)
