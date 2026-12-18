from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import shutil

import psycopg
from psycopg import ClientCursor
from psycopg_pool import ConnectionPool
import pytest

import pete_e.cli.status as health_status
from pete_e.infrastructure.job_repository import PostgresApplicationJobRepository
from pete_e.infrastructure.postgres_dal import PostgresDal
from pete_e.infrastructure.profile_repository import PostgresProfileRepository
from pete_e.infrastructure.schema_migrations import (
    LEGACY_RESET_MISSING_REVISIONS,
    LEDGER_TABLE,
    SchemaMigrationError,
    adopt_legacy_reset_database,
    baseline_database,
    head_revision,
    inspect_database,
    load_manifest,
    preflight_upgrade,
    previous_release_revision,
    reset_development_database,
    upgrade_database,
)
from pete_e.infrastructure.user_repository import PostgresUserRepository


pytestmark = pytest.mark.integration


def _database_name(dsn: str) -> str:
    return str(psycopg.conninfo.conninfo_to_dict(dsn).get("dbname") or "")


def _canonical_checksum(path: Path) -> str:
    return sha256(path.read_text(encoding="utf-8").encode("utf-8")).hexdigest()


def _manually_apply_through(dsn: str, revision: str) -> None:
    migrations = load_manifest()
    with psycopg.connect(dsn, autocommit=True, cursor_factory=ClientCursor) as connection:
        for migration in migrations:
            with connection.transaction():
                connection.execute(migration.path.read_text(encoding="utf-8"))
            if migration.revision == revision:
                return
    raise AssertionError(f"Revision not found: {revision}")


def _manually_apply_except(dsn: str, excluded_revisions: set[str]) -> None:
    with psycopg.connect(dsn, autocommit=True, cursor_factory=ClientCursor) as connection:
        for migration in load_manifest():
            if migration.revision in excluded_revisions:
                continue
            with connection.transaction():
                connection.execute(migration.path.read_text(encoding="utf-8"))


def _seed_representative_previous_release_data(dsn: str) -> None:
    with psycopg.connect(dsn) as connection:
        user_id = connection.execute(
            """
            INSERT INTO auth_users (username, username_normalized, password_hash)
            VALUES ('Retained User', 'retained-user', 'test-hash')
            RETURNING id
            """
        ).fetchone()[0]
        profile_id = connection.execute(
            """
            INSERT INTO user_profiles (slug, display_name, is_default)
            VALUES ('retained-profile', 'Retained Profile', false)
            RETURNING id
            """
        ).fetchone()[0]
        connection.execute(
            "INSERT INTO auth_user_profiles (user_id, profile_id) VALUES (%s, %s)",
            (user_id, profile_id),
        )
        connection.execute(
            """
            INSERT INTO application_jobs (
                id, operation, requester_user_id, status, request_id,
                correlation_id, request_summary
            ) VALUES (
                'retained-job', 'sync', %s, 'queued', 'retained-request',
                'retained-correlation', '{}'::jsonb
            )
            """,
            (user_id,),
        )
        connection.execute(
            """
            INSERT INTO nutrition_log (
                client_event_id, dedupe_fingerprint, eaten_at, local_date,
                protein_g, carbs_g, fat_g, calories_est, source, confidence,
                raw_payload_json
            ) VALUES (
                'retained-event', 'retained-fingerprint', now(), CURRENT_DATE,
                30, 40, 10, 370, 'migration-test', 'high', '{}'::jsonb
            )
            """
        )
        connection.execute(
            "INSERT INTO training_plans (start_date, weeks, is_active) "
            "VALUES (CURRENT_DATE, 1, false)"
        )


def test_empty_database_upgrades_to_head_and_rerun_is_noop(
    disposable_database_factory,
) -> None:
    dsn = disposable_database_factory("fresh")

    before = inspect_database(dsn)
    first = upgrade_database(dsn)
    with psycopg.connect(dsn) as connection:
        ledger_before = connection.execute(
            f"SELECT revision, applied_at FROM {LEDGER_TABLE} ORDER BY position"
        ).fetchall()
        assert connection.execute("SELECT to_regclass('auth_users')").fetchone()[0] == "auth_users"
        assert connection.execute("SELECT to_regclass('application_jobs')").fetchone()[0] == "application_jobs"
        assert connection.execute("SELECT to_regclass('nutrition_log')").fetchone()[0] == "nutrition_log"

    second = upgrade_database(dsn)
    with psycopg.connect(dsn) as connection:
        ledger_after = connection.execute(
            f"SELECT revision, applied_at FROM {LEDGER_TABLE} ORDER BY position"
        ).fetchall()

    assert before.state == "empty"
    assert first.compatible is True
    assert first.current_revision == head_revision()
    assert second == first
    assert ledger_after == ledger_before
    assert len(ledger_after) == len(load_manifest())


def test_previous_release_upgrades_to_head_preserving_representative_data(
    disposable_database_factory,
) -> None:
    dsn = disposable_database_factory("previous")
    previous = previous_release_revision()
    stale = upgrade_database(dsn, target_revision=previous)
    _seed_representative_previous_release_data(dsn)

    upgraded = upgrade_database(dsn)

    with psycopg.connect(dsn) as connection:
        assert connection.execute(
            "SELECT username FROM auth_users WHERE username_normalized = 'retained-user'"
        ).fetchone() == ("Retained User",)
        assert connection.execute(
            "SELECT display_name FROM user_profiles WHERE slug = 'retained-profile'"
        ).fetchone() == ("Retained Profile",)
        assert connection.execute(
            "SELECT operation FROM application_jobs WHERE id = 'retained-job'"
        ).fetchone() == ("sync",)
        assert connection.execute(
            "SELECT protein_g FROM nutrition_log WHERE client_event_id = 'retained-event'"
        ).fetchone() == (30,)
        assert connection.execute("SELECT count(*) FROM training_plans").fetchone() == (1,)
        assert connection.execute("SELECT to_regclass('training_cycle')").fetchone()[0] == "training_cycle"

    assert stale.state == "stale"
    assert stale.current_revision == previous
    assert upgraded.compatible is True


def test_nutrition_profile_migration_preserves_legacy_rows_and_enforces_schema(
    disposable_database_factory,
) -> None:
    dsn = disposable_database_factory("nutrition-scope")
    stage_6 = "20260903_profile_scope_training_plans"
    upgrade_database(dsn, target_revision=stage_6)
    with psycopg.connect(dsn) as connection:
        legacy_id = connection.execute(
            """
            INSERT INTO nutrition_log (
                client_event_id, dedupe_fingerprint, eaten_at, local_date,
                protein_g, carbs_g, fat_g, calories_est, source, confidence,
                raw_payload_json
            ) VALUES (
                'nutrition-migration-legacy', 'nutrition-migration-legacy',
                now(), CURRENT_DATE, 30, 40, 10, 370,
                'migration-test', 'high', '{}'::jsonb
            )
            RETURNING id
            """
        ).fetchone()[0]

    upgraded = upgrade_database(dsn)

    assert upgraded.compatible is True
    assert upgraded.current_revision == "20270104_body_measurements"
    with psycopg.connect(dsn) as connection:
        assert connection.execute(
            "SELECT profile_id FROM nutrition_log WHERE id = %s",
            (legacy_id,),
        ).fetchone() == (None,)
        column = connection.execute(
            """
            SELECT is_nullable
            FROM information_schema.columns
            WHERE table_schema = 'public'
              AND table_name = 'nutrition_log'
              AND column_name = 'profile_id'
            """
        ).fetchone()
        assert column == ("YES",)
        constraint = connection.execute(
            """
            SELECT confdeltype
            FROM pg_constraint
            WHERE conname = 'fk_nutrition_log_profile'
              AND conrelid = 'nutrition_log'::regclass
            """
        ).fetchone()
        assert constraint == ("c",)
        index_names = {
            row[0]
            for row in connection.execute(
                """
                SELECT indexname
                FROM pg_indexes
                WHERE schemaname = 'public'
                  AND tablename = 'nutrition_log'
                """
            ).fetchall()
        }
        assert {
            "ux_nutrition_log_profile_dedupe",
            "ux_nutrition_log_legacy_dedupe",
            "ux_nutrition_log_profile_client_event",
            "ux_nutrition_log_legacy_client_event",
            "ix_nutrition_log_profile_local_date",
            "ix_nutrition_log_profile_id",
        } <= index_names
        assert "ux_nutrition_log_client_event_id" not in index_names

        profile_id = connection.execute(
            """
            INSERT INTO user_profiles (slug, display_name, is_default)
            VALUES ('nutrition-cascade', 'Nutrition Cascade', false)
            RETURNING id
            """
        ).fetchone()[0]
        owned_id = connection.execute(
            """
            INSERT INTO nutrition_log (
                profile_id, client_event_id, dedupe_fingerprint, eaten_at,
                local_date, protein_g, carbs_g, fat_g, calories_est, source,
                confidence, raw_payload_json
            ) VALUES (
                %s, 'nutrition-owned', 'nutrition-owned', now(), CURRENT_DATE,
                30, 40, 10, 370, 'migration-test', 'high', '{}'::jsonb
            )
            RETURNING id
            """,
            (profile_id,),
        ).fetchone()[0]
        connection.execute("DELETE FROM user_profiles WHERE id = %s", (profile_id,))
        assert connection.execute(
            "SELECT count(*) FROM nutrition_log WHERE id = %s",
            (owned_id,),
        ).fetchone() == (0,)
        assert connection.execute(
            "SELECT count(*) FROM nutrition_log WHERE id = %s",
            (legacy_id,),
        ).fetchone() == (1,)


def test_existing_installation_can_be_verified_baselined_without_replay(
    disposable_database_factory,
) -> None:
    dsn = disposable_database_factory("baseline")
    previous = previous_release_revision()
    _manually_apply_through(dsn, previous)
    _seed_representative_previous_release_data(dsn)

    assert inspect_database(dsn).state == "untracked"
    with pytest.raises(SchemaMigrationError, match="without a ledger"):
        upgrade_database(dsn)
    with pytest.raises(SchemaMigrationError, match="confirmation mismatch"):
        baseline_database(
            dsn,
            revision=previous,
            confirm_database="wrong-database",
        )

    adopted = baseline_database(
        dsn,
        revision=previous,
        confirm_database=_database_name(dsn),
    )
    baseline_count = next(
        migration.position for migration in load_manifest() if migration.revision == previous
    )
    with psycopg.connect(dsn) as connection:
        assert connection.execute(
            f"SELECT count(*) FROM {LEDGER_TABLE} WHERE baseline = true"
        ).fetchone() == (baseline_count,)
        assert connection.execute(
            "SELECT count(*) FROM nutrition_log WHERE client_event_id = 'retained-event'"
        ).fetchone() == (1,)

    assert adopted.state == "stale"
    assert upgrade_database(dsn).compatible is True


def test_retired_reset_snapshot_is_repaired_and_adopted_without_replay(
    disposable_database_factory,
) -> None:
    dsn = disposable_database_factory("legacyreset")
    missing_revisions = set(LEGACY_RESET_MISSING_REVISIONS)
    _manually_apply_except(dsn, missing_revisions)
    _seed_representative_previous_release_data(dsn)

    assert inspect_database(dsn).state == "untracked"
    adopted = adopt_legacy_reset_database(
        dsn,
        confirm_database=_database_name(dsn),
    )

    assert adopted.compatible is True
    with psycopg.connect(dsn) as connection:
        ledger = connection.execute(
            f"SELECT revision, baseline FROM {LEDGER_TABLE} ORDER BY position"
        ).fetchall()
        repaired = {revision for revision, baseline in ledger if not baseline}
        assert repaired == missing_revisions
        assert connection.execute(
            "SELECT count(*) FROM nutrition_log WHERE client_event_id = 'retained-event'"
        ).fetchone() == (1,)
        assert connection.execute(
            "SELECT count(*) FROM application_jobs WHERE id = 'retained-job'"
        ).fetchone() == (1,)


def test_failed_migration_rolls_back_schema_and_ledger_then_can_rerun(
    disposable_database_factory,
    tmp_path: Path,
) -> None:
    dsn = disposable_database_factory("failure")
    upgrade_database(dsn)
    copied = tmp_path / "migrations"
    shutil.copytree("pete_e/migrations", copied)
    failing = copied / "99999999_failure_probe.sql"
    failing.write_text(
        "CREATE TABLE migration_failure_probe (id INTEGER PRIMARY KEY);\nSELECT 1 / 0;\n",
        encoding="utf-8",
    )
    manifest_path = copied / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["migrations"].append(
        {
            "revision": failing.stem,
            "filename": failing.name,
            "sha256": _canonical_checksum(failing),
            "transactional": True,
        }
    )
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    with pytest.raises(SchemaMigrationError, match="failed and was rolled back"):
        upgrade_database(dsn, migrations_dir=copied)

    with psycopg.connect(dsn) as connection:
        assert connection.execute(
            "SELECT to_regclass('migration_failure_probe')"
        ).fetchone() == (None,)
        assert connection.execute(
            f"SELECT count(*) FROM {LEDGER_TABLE} WHERE revision = %s",
            (failing.stem,),
        ).fetchone() == (0,)

    failing.write_text(
        "CREATE TABLE migration_failure_probe (id INTEGER PRIMARY KEY);\n",
        encoding="utf-8",
    )
    manifest["migrations"][-1]["sha256"] = _canonical_checksum(failing)
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    rerun = upgrade_database(dsn, migrations_dir=copied)

    assert rerun.compatible is True
    with psycopg.connect(dsn) as connection:
        assert connection.execute(
            "SELECT to_regclass('migration_failure_probe')"
        ).fetchone() == ("migration_failure_probe",)


def test_profile_strength_evidence_migration_preserves_legacy_rows(
    disposable_database_factory,
) -> None:
    dsn = disposable_database_factory("strength-evidence")
    upgrade_database(
        dsn,
        target_revision="20260902_add_strength_programme_episodes",
    )
    with psycopg.connect(dsn, autocommit=True) as connection:
        plan_id = int(
            connection.execute(
                """
                INSERT INTO training_plans (start_date, weeks, is_active)
                VALUES (%s, 1, false)
                RETURNING id
                """,
                (date(2026, 8, 24),),
            ).fetchone()[0]
        )
        connection.execute(
            """
            INSERT INTO training_max (lift_code, tm_kg, source, measured_at)
            VALUES ('bench', 100, 'LEGACY_TEST', %s)
            """,
            (date(2026, 8, 30),),
        )
        connection.execute(
            """
            INSERT INTO strength_test_result (
                plan_id, week_number, lift_code, test_date,
                test_reps, test_weight_kg, e1rm_kg, tm_kg
            ) VALUES (%s, 1, 'bench', %s, 5, 100, 116.7, 105)
            """,
            (plan_id, date(2026, 8, 24)),
        )

    assert upgrade_database(dsn).compatible is True
    with psycopg.connect(dsn) as connection:
        assert connection.execute(
            """
            SELECT lift_code, tm_kg, profile_id
            FROM training_max
            WHERE source = 'LEGACY_TEST'
            """
        ).fetchone() == ("bench", 100, None)
        assert connection.execute(
            """
            SELECT lift_code, tm_kg, profile_id
            FROM strength_test_result
            WHERE plan_id = %s
            """,
            (plan_id,),
        ).fetchone() == ("bench", 105, None)


def test_profile_plan_migration_backfills_links_scopes_active_lanes_and_cascades(
    disposable_database_factory,
) -> None:
    dsn = disposable_database_factory("profile-plans")
    upgrade_database(
        dsn,
        target_revision="20260902_profile_scope_strength_evidence",
    )
    with psycopg.connect(dsn) as connection:
        profile_a = int(
            connection.execute(
                """
                INSERT INTO user_profiles (slug, display_name, is_default)
                VALUES ('plan-owner-a', 'Plan Owner A', false)
                RETURNING id
                """
            ).fetchone()[0]
        )
        profile_b = int(
            connection.execute(
                """
                INSERT INTO user_profiles (slug, display_name, is_default)
                VALUES ('plan-owner-b', 'Plan Owner B', false)
                RETURNING id
                """
            ).fetchone()[0]
        )
        linked_plan = int(
            connection.execute(
                """
                INSERT INTO training_plans (start_date, weeks, is_active, metadata)
                VALUES (%s, 1, true, '{"strength_lifecycle":{"episode_id":1}}')
                RETURNING id
                """,
                (date(2026, 8, 24),),
            ).fetchone()[0]
        )
        unlinked_plan = int(
            connection.execute(
                """
                INSERT INTO training_plans (start_date, weeks, is_active, metadata)
                VALUES (%s, 1, false, '{"strength_lifecycle":{"episode_id":1}}')
                RETURNING id
                """,
                (date(2026, 8, 31),),
            ).fetchone()[0]
        )
        week_id = int(
            connection.execute(
                """
                INSERT INTO training_plan_weeks (plan_id, week_number, is_test)
                VALUES (%s, 1, true)
                RETURNING id
                """,
                (linked_plan,),
            ).fetchone()[0]
        )
        workout_id = int(
            connection.execute(
                """
                INSERT INTO training_plan_workouts (
                    week_id, day_of_week, exercise_id, sets, reps,
                    baseline_sets, comment
                ) VALUES (%s, 1, NULL, 0, 0, 0, 'Assessment')
                RETURNING id
                """,
                (week_id,),
            ).fetchone()[0]
        )
        episode_id = int(
            connection.execute(
                """
                INSERT INTO strength_programme_episodes (
                    profile_id, template_key, template_version,
                    start_date, status
                ) VALUES (%s, 'standard_531', 1, %s, 'active')
                RETURNING id
                """,
                (profile_a, date(2026, 8, 24)),
            ).fetchone()[0]
        )
        stage_id = int(
            connection.execute(
                """
                INSERT INTO strength_episode_stages (
                    episode_id, ordinal, stage_kind, planned_start_date,
                    duration_weeks, status, generated_training_plan_id
                ) VALUES (%s, 0, 'assessment', %s, 1, 'active', %s)
                RETURNING id
                """,
                (episode_id, date(2026, 8, 24), linked_plan),
            ).fetchone()[0]
        )
        evidence_id = int(
            connection.execute(
                """
                INSERT INTO strength_test_result (
                    plan_id, week_number, lift_code, test_date,
                    test_reps, test_weight_kg, e1rm_kg, tm_kg, profile_id
                ) VALUES (%s, 1, 'bench', %s, 5, 100, 116.67, 105, %s)
                RETURNING id
                """,
                (linked_plan, date(2026, 8, 24), profile_a),
            ).fetchone()[0]
        )
        tm_id = int(
            connection.execute(
                """
                INSERT INTO training_max (
                    lift_code, tm_kg, source, measured_at, profile_id
                ) VALUES ('bench', 105, 'MANAGED_TEST', %s, %s)
                RETURNING id
                """,
                (date(2026, 8, 24), profile_a),
            ).fetchone()[0]
        )
        export_id = int(
            connection.execute(
                """
                INSERT INTO wger_export_log (
                    plan_id, week_number, payload_json, checksum
                ) VALUES (%s, 1, '{}', 'profile-plan-delete-proof')
                RETURNING id
                """,
                (linked_plan,),
            ).fetchone()[0]
        )

    assert upgrade_database(dsn).compatible is True
    with psycopg.connect(dsn) as connection:
        assert connection.execute(
            "SELECT profile_id, is_active FROM training_plans WHERE id = %s",
            (linked_plan,),
        ).fetchone() == (profile_a, True)
        assert connection.execute(
            "SELECT profile_id FROM training_plans WHERE id = %s",
            (unlinked_plan,),
        ).fetchone() == (None,)
        assert connection.execute(
            "SELECT status FROM strength_programme_episodes WHERE id = %s",
            (episode_id,),
        ).fetchone() == ("active",)
        assert connection.execute(
            "SELECT to_regclass('ux_training_plans_single_active')"
        ).fetchone() == (None,)
        assert connection.execute(
            "SELECT to_regclass('ux_training_plans_one_active_profile')"
        ).fetchone()[0] == "ux_training_plans_one_active_profile"
        assert connection.execute(
            "SELECT to_regclass('ux_training_plans_one_active_legacy')"
        ).fetchone()[0] == "ux_training_plans_one_active_legacy"

        legacy_plan = int(
            connection.execute(
                """
                INSERT INTO training_plans (start_date, weeks, is_active, profile_id)
                VALUES (%s, 1, true, NULL)
                RETURNING id
                """,
                (date(2026, 9, 7),),
            ).fetchone()[0]
        )
        profile_b_plan = int(
            connection.execute(
                """
                INSERT INTO training_plans (start_date, weeks, is_active, profile_id)
                VALUES (%s, 1, true, %s)
                RETURNING id
                """,
                (date(2026, 9, 7), profile_b),
            ).fetchone()[0]
        )
        with pytest.raises(psycopg.errors.UniqueViolation):
            with connection.transaction():
                connection.execute(
                    """
                    INSERT INTO training_plans (start_date, weeks, is_active, profile_id)
                    VALUES (%s, 1, true, %s)
                    """,
                    (date(2026, 9, 14), profile_b),
                )
        with pytest.raises(psycopg.errors.UniqueViolation):
            with connection.transaction():
                connection.execute(
                    """
                    INSERT INTO training_plans (start_date, weeks, is_active, profile_id)
                    VALUES (%s, 1, true, NULL)
                    """,
                    (date(2026, 9, 14),),
                )
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            with connection.transaction():
                connection.execute(
                    """
                    INSERT INTO training_plans (start_date, weeks, is_active, profile_id)
                    VALUES (%s, 1, false, 999999999)
                    """,
                    (date(2026, 9, 14),),
                )

        connection.execute("DELETE FROM user_profiles WHERE id = %s", (profile_a,))

    with psycopg.connect(dsn) as connection:
        for table, row_id in (
            ("strength_episode_stages", stage_id),
            ("strength_programme_episodes", episode_id),
            ("training_plan_workouts", workout_id),
            ("training_plan_weeks", week_id),
            ("strength_test_result", evidence_id),
            ("training_max", tm_id),
            ("wger_export_log", export_id),
            ("training_plans", linked_plan),
        ):
            assert connection.execute(
                f"SELECT count(*) FROM {table} WHERE id = %s",
                (row_id,),
            ).fetchone() == (0,)
        assert connection.execute(
            "SELECT id FROM training_plans WHERE id IN (%s, %s) ORDER BY id",
            (legacy_plan, profile_b_plan),
        ).fetchall() == [(legacy_plan,), (profile_b_plan,)]


def test_profile_plan_migration_rejects_conflicting_authoritative_owners(
    disposable_database_factory,
) -> None:
    dsn = disposable_database_factory("profile-conflict")
    upgrade_database(
        dsn,
        target_revision="20260902_profile_scope_strength_evidence",
    )
    with psycopg.connect(dsn) as connection:
        profile_ids = [
            int(
                connection.execute(
                    """
                    INSERT INTO user_profiles (slug, display_name, is_default)
                    VALUES (%s, %s, false)
                    RETURNING id
                    """,
                    (f"conflict-{suffix}", f"Conflict {suffix}"),
                ).fetchone()[0]
            )
            for suffix in ("a", "b")
        ]
        plan_id = int(
            connection.execute(
                """
                INSERT INTO training_plans (start_date, weeks, is_active)
                VALUES (%s, 1, true)
                RETURNING id
                """,
                (date(2026, 8, 24),),
            ).fetchone()[0]
        )
        connection.execute("DROP INDEX ux_strength_episode_stages_generated_plan")
        for offset, profile_id in enumerate(profile_ids):
            episode_id = int(
                connection.execute(
                    """
                    INSERT INTO strength_programme_episodes (
                        profile_id, template_key, template_version,
                        start_date, status
                    ) VALUES (%s, 'standard_531', 1, %s, 'active')
                    RETURNING id
                    """,
                    (profile_id, date(2026, 8, 24 + offset)),
                ).fetchone()[0]
            )
            connection.execute(
                """
                INSERT INTO strength_episode_stages (
                    episode_id, ordinal, stage_kind, planned_start_date,
                    duration_weeks, status, generated_training_plan_id
                ) VALUES (%s, 0, 'assessment', %s, 1, 'active', %s)
                """,
                (episode_id, date(2026, 8, 24 + offset), plan_id),
            )

    migration = next(
        item
        for item in load_manifest()
        if item.revision == "20260903_profile_scope_training_plans"
    )
    with pytest.raises(
        psycopg.errors.RaiseException,
        match="conflicting authoritative episode owners",
    ):
        with psycopg.connect(dsn, cursor_factory=ClientCursor) as connection:
            connection.execute(migration.path.read_text(encoding="utf-8"))

    with psycopg.connect(dsn) as connection:
        assert connection.execute(
            """
            SELECT count(*)
            FROM information_schema.columns
            WHERE table_schema = 'public'
              AND table_name = 'training_plans'
              AND column_name = 'profile_id'
            """
        ).fetchone() == (0,)
        assert connection.execute(
            f"SELECT count(*) FROM {LEDGER_TABLE} WHERE revision = %s",
            ("20260903_profile_scope_training_plans",),
        ).fetchone() == (0,)


def test_readiness_fails_when_stale_and_succeeds_at_head(
    disposable_database_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dsn = disposable_database_factory("readiness")
    monkeypatch.setattr(health_status, "get_database_url", lambda: dsn)

    assert health_status.check_database(timeout=2).ok is False
    upgrade_database(dsn, target_revision=previous_release_revision())
    assert health_status.check_database(timeout=2).ok is False
    upgrade_database(dsn)
    result = health_status.check_database(timeout=2)

    assert result.ok is True
    assert head_revision() in result.detail

    with psycopg.connect(dsn) as connection:
        # Remove only the new dependent key in this disposable corruption test.
        connection.execute("ALTER TABLE food_receipts DROP CONSTRAINT food_receipts_log_id_fkey")
        connection.execute("DROP TABLE nutrition_log")
    incomplete = health_status.check_database(timeout=2)

    assert incomplete.ok is False
    assert "incomplete" in incomplete.detail


def test_preflight_refuses_untracked_schema_before_any_upgrade(
    disposable_database_factory,
) -> None:
    dsn = disposable_database_factory("preflight")
    _manually_apply_through(dsn, previous_release_revision())

    with pytest.raises(SchemaMigrationError, match="preflight refused state=untracked"):
        preflight_upgrade(dsn)
    assert inspect_database(dsn).state == "untracked"


def test_guarded_development_reset_rebuilds_only_confirmed_test_database(
    disposable_database_factory,
) -> None:
    dsn = disposable_database_factory("reset")
    upgrade_database(dsn)
    with psycopg.connect(dsn) as connection:
        connection.execute("CREATE TABLE reset_marker (id INTEGER)")

    reset = reset_development_database(
        dsn,
        confirm_database=_database_name(dsn),
        destructive_confirmation=True,
    )

    assert reset.compatible is True
    with psycopg.connect(dsn) as connection:
        assert connection.execute("SELECT to_regclass('reset_marker')").fetchone() == (None,)


def test_auth_jobs_profile_and_nutrition_repositories_smoke_at_head(
    disposable_database_factory,
) -> None:
    dsn = disposable_database_factory("repositories")
    upgrade_database(dsn)
    pool = ConnectionPool(conninfo=dsn, min_size=1, max_size=2, open=True)
    try:
        users = PostgresUserRepository(pool=pool)
        profiles = PostgresProfileRepository(pool=pool)
        jobs = PostgresApplicationJobRepository(pool=pool)
        dal = PostgresDal(pool=pool)

        user = users.create_user(
            username="Repository User",
            username_normalized="repository-user",
            email=None,
            email_normalized=None,
            display_name="Repository User",
            password_hash="test-hash",
            roles=("owner",),
        )
        session = users.create_session(
            user_id=user.id,
            token_hash="a" * 64,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        profile = profiles.create_profile(
            slug="repository-profile",
            display_name="Repository Profile",
            date_of_birth=None,
            height_cm=None,
            goal_weight_kg=None,
            timezone="Europe/London",
            is_default=False,
            owner_user_id=user.id,
        )
        job = jobs.create(
            job_id="repository-job",
            operation="sync",
            requester_user_id=user.id,
            requester_username=user.username,
            auth_scheme="session",
            request_id="repository-request",
            correlation_id="repository-correlation",
            request_summary={"lane": "migration-smoke"},
        )
        nutrition, duplicate = dal.insert_nutrition_log(
            {
                "client_event_id": "repository-event",
                "dedupe_fingerprint": "repository-fingerprint",
                "eaten_at": datetime.now(timezone.utc),
                "local_date": date.today(),
                "protein_g": 30,
                "carbs_g": 40,
                "fat_g": 10,
                "alcohol_g": 0,
                "fiber_g": 5,
                "estimated_total_calories": 370,
                "calories_est": 370,
                "source": "migration-smoke",
                "context": None,
                "confidence": "high",
                "meal_label": "smoke",
                "notes": None,
                "raw_payload_json": {"lane": "migration-smoke"},
            }
        )

        assert users.get_user_for_active_session("a" * 64, datetime.now(timezone.utc)).id == user.id
        assert session.user_id == user.id
        assert profiles.get_profile_by_slug_for_user(user.id, profile.slug).id == profile.id
        assert jobs.get(job.id).operation == "sync"
        assert duplicate is False
        assert nutrition["client_event_id"] == "repository-event"
    finally:
        pool.close()


def test_job_ownership_migration_abandons_unowned_legacy_running_rows(
    disposable_database_factory,
) -> None:
    dsn = disposable_database_factory("jobownership")
    upgrade_database(dsn, target_revision=previous_release_revision())
    with psycopg.connect(dsn) as connection:
        connection.execute(
            """
            INSERT INTO application_jobs (
                id, operation, status, request_id, correlation_id, request_summary
            ) VALUES (
                'legacy-unowned-running', 'sync', 'running',
                'legacy-unowned-running', 'legacy-unowned-running', '{}'::jsonb
            )
            """
        )
        connection.execute(
            """
            INSERT INTO application_operation_locks (lock_name, operation, job_id)
            VALUES ('high_risk_operation', 'sync', 'legacy-unowned-running')
            """
        )

    assert upgrade_database(dsn).compatible is True
    with psycopg.connect(dsn) as connection:
        assert connection.execute(
            "SELECT status, abandon_reason FROM application_jobs WHERE id = %s",
            ("legacy-unowned-running",),
        ).fetchone() == ("abandoned", "ownership_migration")
        assert connection.execute(
            "SELECT count(*) FROM application_operation_locks WHERE job_id = %s",
            ("legacy-unowned-running",),
        ).fetchone() == (0,)


def test_structured_running_migration_preserves_legacy_rows_and_adds_owner(
    disposable_database_factory,
) -> None:
    dsn = disposable_database_factory("runningscope")
    upgrade_database(dsn, target_revision="20260905_profile_scope_health_sources")
    workout_id = "10000000-0000-0000-0000-000000000001"
    with psycopg.connect(dsn) as connection:
        type_id = connection.execute(
            'INSERT INTO "WorkoutType" (name) VALUES (\'Outdoor Run\') RETURNING type_id'
        ).fetchone()[0]
        device_id = connection.execute(
            'INSERT INTO "Device" (name) VALUES (\'Migration Watch\') RETURNING device_id'
        ).fetchone()[0]
        connection.execute(
            """
            INSERT INTO "Workout" (
                workout_id, type_id, device_id, start_time, end_time, duration_sec,
                total_distance_km
            ) VALUES (%s, %s, %s, TIMESTAMP '2026-09-01 08:00:00',
                      TIMESTAMP '2026-09-01 08:30:00', 1800, 5)
            """,
            (workout_id, type_id, device_id),
        )

    upgraded = upgrade_database(dsn)

    assert upgraded.compatible is True
    assert upgraded.current_revision == "20270104_body_measurements"
    with psycopg.connect(dsn) as connection:
        assert connection.execute(
            'SELECT profile_id FROM "Workout" WHERE workout_id = %s',
            (workout_id,),
        ).fetchone() == (None,)
        assert connection.execute(
            """
            SELECT is_nullable
            FROM information_schema.columns
            WHERE table_schema = 'public'
              AND table_name = 'Workout'
              AND column_name = 'profile_id'
            """
        ).fetchone() == ("YES",)
        assert connection.execute(
            """
            SELECT confdeltype
            FROM pg_constraint
            WHERE conname = 'fk_workout_profile'
              AND conrelid = '"Workout"'::regclass
            """
        ).fetchone() == ("r",)
        assert connection.execute(
            "SELECT to_regclass('ix_workout_profile_start_time')"
        ).fetchone() == ("ix_workout_profile_start_time",)

def test_daily_summary_repeat_upgrade(disposable_database_factory) -> None:
    dsn = disposable_database_factory("repeat-summary")
    upgrade_database(dsn, target_revision="20261220_j06d_daily")
    with ConnectionPool(dsn, min_size=1, max_size=1) as pool:
        dal = PostgresDal(pool=pool)
        with pytest.raises(psycopg.errors.DuplicateTable) as failure:
            dal.refresh_daily_summary(days=1)
        assert failure.value.sqlstate == "42P07"
        with pool.connection() as connection:
            assert connection.execute(
                "SELECT count(*) FROM daily_summary"
            ).fetchone() == (0,)
            connection.execute("CREATE TABLE public.tmp_daily_summary (marker integer)")
            connection.execute("INSERT INTO public.tmp_daily_summary VALUES (42)")

        assert upgrade_database(dsn).compatible
        dal.refresh_daily_summary(days=1)
        with pool.connection() as connection:
            assert connection.execute(
                "SELECT count(*) FROM daily_summary"
            ).fetchone() == (2,)
            assert connection.execute(
                "SELECT * FROM public.tmp_daily_summary"
            ).fetchone() == (42,)
            assert connection.execute(
                "SELECT to_regclass('pg_temp.tmp_daily_summary')"
            ).fetchone() == (None,)
