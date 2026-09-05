from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

import pytest

from pete_e.cli import messenger
from pete_e.domain import narrative_builder
from pete_e.domain.narrative_builder import NarrativeBuilder
from pete_e.infrastructure.schema_migrations import load_manifest


def _schema_history_sql() -> str:
    return "\n".join(
        migration.path.read_text(encoding="utf-8") for migration in load_manifest()
    )


class _DeterministicRandom:
    def choice(self, seq):
        if not seq:
            raise ValueError("choice sequence was empty")
        return seq[0]
        """Perform choice."""

    def randint(self, a, b):
        return a
        """Perform randint."""

    def random(self):
        return 0.0
        """Perform random."""
    """Represent DeterministicRandom."""


@pytest.fixture
def fixed_random(monkeypatch):
    deterministic = _DeterministicRandom()
    monkeypatch.setattr(narrative_builder, "random", deterministic)
    monkeypatch.setattr(narrative_builder.narrative_utils.random, "random", lambda: 0.99)
    monkeypatch.setattr(narrative_builder.narrative_utils.random, "choice", lambda seq: seq[0])
    return deterministic
    """Perform fixed random."""


@pytest.fixture(autouse=True)
def stub_phrase_picker(monkeypatch):
    monkeypatch.setattr(narrative_builder, "phrase_for", lambda *_, **__: "Keep composing!")
    """Perform stub phrase picker."""


def _extract_table_columns(sql_text: str, table_name: str) -> list[str]:
    pattern = rf"CREATE\s+(?:TEMPORARY\s+|TEMP\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?{re.escape(table_name)}\s*\((.*?)\)\s*(?:ON\s+COMMIT\s+\w+\s*)?;"
    match = re.search(pattern, sql_text, flags=re.IGNORECASE | re.DOTALL)
    if match is None:
        raise AssertionError(f"Could not find definition for table '{table_name}'.")

    block = match.group(1)
    columns: list[str] = []
    for line in block.splitlines():
        stripped = line.strip().rstrip(",")
        if not stripped or stripped.startswith("--"):
            continue
        column_name = stripped.split()[0].strip('"')
        columns.append(column_name)
    return columns
    """Perform extract table columns."""


def test_withings_daily_table_includes_body_composition_columns():
    schema_sql = _schema_history_sql()

    for column in (
        "muscle_pct",
        "water_pct",
        "fat_free_mass_kg",
        "fat_mass_kg",
        "muscle_mass_kg",
        "water_mass_kg",
        "bone_mass_kg",
        "visceral_fat_index",
        "bmr_kcal_day",
        "nerve_health_score_feet",
        "metabolic_age_years",
    ):
        assert column in schema_sql
    """Perform test withings daily table includes body composition columns."""


def test_withings_raw_measure_group_table_is_present() -> None:
    schema_sql = _schema_history_sql()
    columns = _extract_table_columns(schema_sql, "withings_measure_groups")

    assert columns[:4] == ["grpid", "day", "measured_at", "created_at_source"]
    assert "raw_payload_json" in columns
    """Perform test withings raw measure group table is present."""


def test_body_age_table_tracks_enriched_body_comp_usage() -> None:
    schema_sql = _schema_history_sql()

    assert "used_enriched_body_comp" in schema_sql
    assert "v_enriched_body_comp_rows" in schema_sql
    assert "visceral_fat_index" in schema_sql
    assert "used_enriched_body_comp = EXCLUDED.used_enriched_body_comp" in schema_sql
    """Perform test body age table tracks enriched body comp usage."""


def test_training_plan_schema_includes_profile_active_indexes_and_core_pool() -> None:
    schema_sql = _schema_history_sql()

    # The historical global index is introduced and then retired at Stage 5.
    assert "CREATE UNIQUE INDEX IF NOT EXISTS ux_training_plans_single_active" in schema_sql
    assert "DROP INDEX ux_training_plans_single_active" in schema_sql
    assert "CREATE UNIQUE INDEX ux_training_plans_one_active_profile" in schema_sql
    assert "CREATE UNIQUE INDEX ux_training_plans_one_active_legacy" in schema_sql
    assert "programmed_difficulty" in schema_sql
    core_pool_columns = _extract_table_columns(schema_sql, "core_pool")
    assert core_pool_columns == ["exercise_id"]
    assert "ADD COLUMN IF NOT EXISTS difficulty" in schema_sql
    metadata_columns = _extract_table_columns(schema_sql, "exercise_programming_metadata")
    assert metadata_columns[:2] == ["exercise_id", "difficulty"]
    assert "eligible_core" in metadata_columns
    assert "eligible_deadlift_assistance" in metadata_columns
    unlock_columns = _extract_table_columns(schema_sql, "exercise_difficulty_unlock_state")
    assert unlock_columns[:2] == ["scope", "current_cap"]
    assert "CHECK (difficulty BETWEEN 0 AND 10)" in schema_sql
    """Perform test training plan schema includes single active index and core pool."""


def test_training_plan_profile_migration_is_owned_and_legacy_compatible() -> None:
    migration = next(
        item
        for item in load_manifest()
        if item.revision == "20260903_profile_scope_training_plans"
    ).path.read_text(encoding="utf-8")

    assert "ADD COLUMN profile_id BIGINT" in migration
    assert "fk_training_plans_profile" in migration
    assert "REFERENCES user_profiles(id) ON DELETE CASCADE" in migration
    assert "ux_training_plans_one_active_profile" in migration
    assert "WHERE is_active = true AND profile_id IS NOT NULL" in migration
    assert "ux_training_plans_one_active_legacy" in migration
    assert "WHERE is_active = true AND profile_id IS NULL" in migration
    assert "DROP INDEX ux_training_plans_single_active" in migration
    assert "SET profile_id = episode.profile_id" in migration
    assert "stage.generated_training_plan_id = plan.id" in migration
    assert "CREATE FUNCTION sp_plan_for_day(p_date DATE, p_profile_id BIGINT)" in migration
    assert "CREATE FUNCTION sp_plan_for_week(p_start_date DATE, p_profile_id BIGINT)" in migration
    assert "GRANT EXECUTE ON FUNCTION sp_plan_for_day(DATE, BIGINT)" in migration
    assert "GRANT EXECUTE ON FUNCTION sp_plan_for_week(DATE, BIGINT)" in migration


def test_nutrition_profile_migration_is_nullable_scoped_and_non_backfilling() -> None:
    migration = next(
        item
        for item in load_manifest()
        if item.revision == "20260904_profile_scope_nutrition_logs"
    ).path.read_text(encoding="utf-8")

    assert "ADD COLUMN profile_id BIGINT" in migration
    assert "fk_nutrition_log_profile" in migration
    assert "REFERENCES user_profiles(id) ON DELETE CASCADE" in migration
    assert "ux_nutrition_log_profile_dedupe" in migration
    assert "WHERE profile_id IS NOT NULL" in migration
    assert "ux_nutrition_log_legacy_dedupe" in migration
    assert "WHERE profile_id IS NULL" in migration
    assert "ix_nutrition_log_profile_local_date" in migration
    assert "ix_nutrition_log_profile_id" in migration
    assert "UPDATE nutrition_log" not in migration


def test_schema_permissions_block_only_grants_to_pete_user_when_role_exists() -> None:
    schema_sql = _schema_history_sql()

    assert "IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pete_user') THEN" in schema_sql
    assert "GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO pete_user;" in schema_sql
    assert "GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public TO pete_user;" in schema_sql
    """Perform test schema permissions block only grants to pete user when role exists."""


def test_profile_running_goal_schema_is_scoped_complete_and_non_bootstrapping() -> None:
    migration = next(
        item
        for item in load_manifest()
        if item.revision == "20260831_add_profile_running_goals"
    ).path.read_text(encoding="utf-8")

    assert "CREATE TABLE IF NOT EXISTS profile_running_goals" in migration
    assert "profile_id BIGINT PRIMARY KEY" in migration
    assert "REFERENCES user_profiles(id) ON DELETE CASCADE" in migration
    assert "target_race TEXT" in migration
    assert "race_date DATE" in migration
    assert "target_time TEXT" in migration
    assert "weight_loss_target_kg DOUBLE PRECISION" in migration
    assert "created_at TIMESTAMPTZ NOT NULL DEFAULT now()" in migration
    assert "updated_at TIMESTAMPTZ NOT NULL DEFAULT now()" in migration
    assert "INSERT INTO profile_running_goals" not in migration
    assert "DROP TABLE" not in migration


def test_strength_programme_schema_is_additive_profile_owned_and_constrained() -> None:
    migration = next(
        item
        for item in load_manifest()
        if item.revision == "20260902_add_strength_programme_episodes"
    ).path.read_text(encoding="utf-8")

    assert "CREATE TABLE strength_programme_episodes" in migration
    assert "CREATE TABLE strength_episode_stages" in migration
    assert "CREATE TABLE strength_slot_assignments" in migration
    assert "REFERENCES user_profiles(id) ON DELETE CASCADE" in migration
    assert "ux_strength_programme_episodes_one_active_profile" in migration
    assert "uq_strength_episode_stage_ordinal" in migration
    assert "ux_strength_episode_stages_generated_plan" in migration
    assert "PRIMARY KEY (episode_id, slot_key)" in migration
    assert "REFERENCES wger_exercise(id) ON DELETE RESTRICT" in migration
    assert "INSERT INTO strength_programme_episodes" not in migration
    assert "DROP TABLE" not in migration


def test_strength_evidence_schema_is_profile_scoped_and_legacy_compatible() -> None:
    migration = next(
        item
        for item in load_manifest()
        if item.revision == "20260902_profile_scope_strength_evidence"
    ).path.read_text(encoding="utf-8")

    assert migration.count("ADD COLUMN profile_id BIGINT") == 2
    assert migration.count("REFERENCES user_profiles(id) ON DELETE CASCADE") == 2
    assert "ux_training_max_profile_lift_measured_at" in migration
    assert "WHERE profile_id IS NOT NULL" in migration
    assert "ux_training_max_legacy_lift_measured_at" in migration
    assert "WHERE profile_id IS NULL" in migration
    assert "UPDATE training_max" not in migration
    assert "UPDATE strength_test_result" not in migration
    assert "DROP TABLE" not in migration


def test_structured_running_schema_adds_only_nullable_source_ownership() -> None:
    migration = next(
        item
        for item in load_manifest()
        if item.revision == "20260906_profile_scope_structured_running"
    ).path.read_text(encoding="utf-8")

    assert 'ALTER TABLE "Workout"' in migration
    assert "ADD COLUMN profile_id BIGINT" in migration
    assert "REFERENCES user_profiles(id) ON DELETE RESTRICT" in migration
    assert "ix_workout_profile_start_time" in migration
    assert "UPDATE \"Workout\"" not in migration
    assert "DROP TABLE" not in migration


_EXPECTED_DAILY_SUMMARY_COLUMNS = {
    "muscle_pct",
    "water_pct",
    "fat_free_mass_kg",
    "fat_mass_kg",
    "muscle_mass_kg",
    "water_mass_kg",
    "bone_mass_kg",
    "visceral_fat_index",
    "bmr_kcal_day",
    "nerve_health_score_feet",
    "metabolic_age_years",
    "hrv_sdnn_ms",
    "vo2_max",
    "flights_climbed",
    "respiratory_rate",
    "walking_hr_avg",
    "blood_oxygen_saturation",
    "wrist_temperature",
    "time_in_daylight",
    "cardio_recovery",
    "hr_avg",
    "hr_max",
    "hr_min",
    "sleep_total_minutes",
    "sleep_rem_minutes",
    "sleep_deep_minutes",
    "sleep_core_minutes",
    "sleep_awake_minutes",
    "body_age_years",
    "body_age_delta_years",
    "strength_volume_kg",
    "distance_m",
    "exercise_minutes",
    "calories_resting",
    "stand_minutes",
}


def test_daily_summary_view_select_includes_expected_columns() -> None:
    sql_text = _schema_history_sql()

    for column in _EXPECTED_DAILY_SUMMARY_COLUMNS:
        assert column in sql_text, f"Expected column '{column}' in migration history."
    """Perform test daily summary view select includes expected columns."""


def test_daily_summary_pipeline_surfaces_new_schema_fields(monkeypatch, fixed_random):
    target = date(2025, 9, 21)
    summary_row = {
        "date": target,
        "weight_kg": 82.0,
        "body_fat_pct": 18.5,
        "muscle_pct": 41.8,
        "water_pct": 55.2,
        "hr_resting": 52,
        "hrv_sdnn_ms": 75.0,
        "steps": 9800,
        "calories_active": 760,
        "sleep_asleep_minutes": 420,
    }

    history_rows: list[dict[str, Any]] = []
    for offset in range(14):
        day = target - timedelta(days=offset)
        history_rows.append(
            {
                "date": day,
                "muscle_pct": 42.0 if offset < 7 else 39.5,
                "hrv_sdnn_ms": 75.0 if offset == 0 else (70.0 if offset < 7 else 65.0),
            }
        )

    class StubDal:
        def __init__(self):
            self.summary_calls: list[date | None] = []
            self.history_requests: list[int] = []
            """Initialize this object."""

        def get_daily_summary(self, target_date: date | None) -> dict[str, Any]:
            self.summary_calls.append(target_date)
            return dict(summary_row)
            """Perform get daily summary."""

        def get_historical_metrics(self, days: int) -> list[dict[str, Any]]:
            self.history_requests.append(days)
            return list(history_rows)
            """Perform get historical metrics."""

        def get_historical_data(self, start_date: date, end_date: date) -> list[dict[str, Any]]:
            return []
            """Perform get historical data."""
        """Represent StubDal."""

    class StubOrchestrator:
        def __init__(self):
            self.dal = StubDal()
            self.narrative_builder = NarrativeBuilder()
            self.summary_requests: list[date | None] = []
            """Initialize this object."""

        def get_daily_summary(self, target_date: date | None = None) -> str:
            self.summary_requests.append(target_date)
            summary_data = self.dal.get_daily_summary(target_date)
            return self.narrative_builder.build_daily_summary(summary_data)
            """Perform get daily summary."""
        """Represent StubOrchestrator."""

    monkeypatch.setattr(messenger.body_age, "get_body_age_trend", lambda *_, **__: None)

    orch = StubOrchestrator()
    summary = messenger.build_daily_summary(orchestrator=orch, target_date=target)

    assert "- Muscle: 41.8%" in summary
    assert "- Hydration: 55.2%" in summary
    assert "Muscle trend: 42.0% avg this week (up 2.5% vs prior)." in summary
    assert "HRV: 75 ms" in summary
    assert "↗" in summary
    assert orch.summary_requests == [target]
    assert orch.dal.summary_calls == [target]
    assert 14 in orch.dal.history_requests
    """Perform test daily summary pipeline surfaces new schema fields."""
