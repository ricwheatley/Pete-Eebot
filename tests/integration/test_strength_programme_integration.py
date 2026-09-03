from __future__ import annotations

from datetime import date
from uuid import uuid4

import psycopg
import pytest
from psycopg.types.json import Json
from psycopg_pool import ConnectionPool

from pete_e.domain.strength_programme import (
    PETE_531_STRENGTH_TEMPLATE,
    StrengthSlotAssignment,
    StrengthStageStatus,
)
from pete_e.infrastructure.strength_programme_repository import (
    PostgresStrengthProgrammeRepository,
    StrengthProgrammeRepositoryConflict,
)


pytestmark = pytest.mark.integration


def _assignments(exercise_ids: list[int]) -> tuple[StrengthSlotAssignment, ...]:
    return tuple(
        StrengthSlotAssignment(
            slot_key=slot.key,
            exercise_id=exercise_id,
            programmed_difficulty=1,
            difficulty_cap_used=2,
            selection_policy_version="integration-v1",
            candidate_pool_hash="integration-candidates",
            eligible_candidate_count=3,
        )
        for slot, exercise_id in zip(
            PETE_531_STRENGTH_TEMPLATE.slots,
            exercise_ids,
            strict=True,
        )
    )


def test_strength_episode_constraints_profile_isolation_and_plan_linkage(
    postgres_test_dsn: str,
) -> None:
    exercise_ids = list(range(20_001, 20_013))
    with psycopg.connect(postgres_test_dsn, autocommit=True) as connection:
        profile_id = int(
            connection.execute(
                "SELECT id FROM user_profiles WHERE slug = 'default'"
            ).fetchone()[0]
        )
        for exercise_id in exercise_ids:
            connection.execute(
                """
                INSERT INTO wger_exercise (id, uuid, name, is_main_lift)
                VALUES (%s, %s, %s, false)
                """,
                (exercise_id, uuid4(), f"Episode exercise {exercise_id}"),
            )
        second_profile_id = int(
            connection.execute(
                """
                INSERT INTO user_profiles (slug, display_name, is_default)
                VALUES ('episode-two', 'Episode Two', false)
                RETURNING id
                """
            ).fetchone()[0]
        )

    pool = ConnectionPool(
        conninfo=postgres_test_dsn,
        min_size=1,
        max_size=1,
        open=True,
    )
    repository = PostgresStrengthProgrammeRepository(pool=pool)
    try:
        first = repository.create_episode(
            profile_id=profile_id,
            template=PETE_531_STRENGTH_TEMPLATE,
            start_date=date(2026, 9, 7),
            assignments=_assignments(exercise_ids),
        )
        second = repository.create_episode(
            profile_id=second_profile_id,
            template=PETE_531_STRENGTH_TEMPLATE,
            start_date=date(2026, 9, 7),
            assignments=_assignments(exercise_ids),
        )

        assert len(first.stages) == 4
        assert len(first.assignments) == 12
        assert second.episode.profile_id != first.episode.profile_id
        assert repository.get_active_for_profile(profile_id).episode.id == first.episode.id
        assert repository.get_active_for_profile(second_profile_id).episode.id == second.episode.id

        with psycopg.connect(postgres_test_dsn) as connection:
            with pytest.raises(psycopg.errors.UniqueViolation):
                connection.execute(
                    """
                    INSERT INTO strength_programme_episodes (
                        profile_id, template_key, template_version, start_date
                    )
                    VALUES (%s, 'pete-531-strength', 1, %s)
                    """,
                    (profile_id, date(2027, 1, 4)),
                )

        with psycopg.connect(postgres_test_dsn) as connection:
            with pytest.raises(psycopg.errors.UniqueViolation):
                connection.execute(
                    """
                    INSERT INTO strength_episode_stages (
                        episode_id, ordinal, stage_kind, block_number,
                        planned_start_date, duration_weeks
                    )
                    VALUES (%s, 0, 'assessment', NULL, %s, 1)
                    """,
                    (first.episode.id, first.episode.start_date),
                )

        first_assignment = first.assignments[0]
        with psycopg.connect(postgres_test_dsn) as connection:
            with pytest.raises(psycopg.errors.UniqueViolation):
                connection.execute(
                    """
                    INSERT INTO strength_slot_assignments (
                        episode_id, slot_key, exercise_id,
                        programmed_difficulty, difficulty_cap_used,
                        selection_policy_version, candidate_pool_hash,
                        eligible_candidate_count
                    )
                    VALUES (%s, %s, %s, 1, 2, 'duplicate-test', 'hash', 1)
                    """,
                    (
                        first.episode.id,
                        first_assignment.slot_key,
                        first_assignment.exercise_id,
                    ),
                )

        with pytest.raises(StrengthProgrammeRepositoryConflict, match="already has active"):
            repository.create_episode(
                profile_id=profile_id,
                template=PETE_531_STRENGTH_TEMPLATE,
                start_date=date(2027, 1, 4),
                assignments=_assignments(exercise_ids),
            )

        stage_zero = first.stage(0)
        metadata = {
            "strength_lifecycle": {
                "episode_id": first.episode.id,
                "stage_id": stage_zero.id,
                "stage_ordinal": 0,
            }
        }
        with psycopg.connect(postgres_test_dsn, autocommit=True) as connection:
            connection.execute("UPDATE training_plans SET is_active = false")
            null_owner_plan_id = int(
                connection.execute(
                    """
                    INSERT INTO training_plans (
                        start_date, weeks, is_active, metadata, profile_id
                    ) VALUES (%s, 1, true, %s, NULL)
                    RETURNING id
                    """,
                    (first.episode.start_date, Json(metadata)),
                ).fetchone()[0]
            )
        with pytest.raises(
            StrengthProgrammeRepositoryConflict,
            match="not owned by profile",
        ):
            repository.link_stage_plan(
                episode_id=first.episode.id,
                stage_ordinal=0,
                plan_id=null_owner_plan_id,
                transition_source="integration-test",
                transition_reason="must not adopt legacy ownership",
            )

        with psycopg.connect(postgres_test_dsn, autocommit=True) as connection:
            connection.execute(
                "UPDATE training_plans SET is_active = false WHERE id = %s",
                (null_owner_plan_id,),
            )
            wrong_owner_plan_id = int(
                connection.execute(
                    """
                    INSERT INTO training_plans (
                        start_date, weeks, is_active, metadata, profile_id
                    ) VALUES (%s, 1, true, %s, %s)
                    RETURNING id
                    """,
                    (first.episode.start_date, Json(metadata), second_profile_id),
                ).fetchone()[0]
            )
        with pytest.raises(
            StrengthProgrammeRepositoryConflict,
            match="not owned by profile",
        ):
            repository.link_stage_plan(
                episode_id=first.episode.id,
                stage_ordinal=0,
                plan_id=wrong_owner_plan_id,
                transition_source="integration-test",
                transition_reason="must not adopt another profile",
            )

        with psycopg.connect(postgres_test_dsn, autocommit=True) as connection:
            connection.execute(
                "UPDATE training_plans SET is_active = false WHERE id = %s",
                (wrong_owner_plan_id,),
            )
            plan_id = int(
                connection.execute(
                    """
                    INSERT INTO training_plans (
                        start_date, weeks, is_active, metadata, profile_id
                    ) VALUES (%s, 1, true, %s, %s)
                    RETURNING id
                    """,
                    (first.episode.start_date, Json(metadata), profile_id),
                ).fetchone()[0]
            )
        linked = repository.link_stage_plan(
            episode_id=first.episode.id,
            stage_ordinal=0,
            plan_id=plan_id,
            transition_source="integration-test",
            transition_reason="assessment generated",
        )
        assert linked.stage(0).status is StrengthStageStatus.ACTIVE
        assert linked.stage(0).generated_training_plan_id == plan_id
        retried_link = repository.link_stage_plan(
            episode_id=first.episode.id,
            stage_ordinal=0,
            plan_id=plan_id,
            transition_source="integration-test-retry",
            transition_reason="same assessment retried",
        )
        assert retried_link.stage(0).generated_training_plan_id == plan_id

        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            with psycopg.connect(postgres_test_dsn) as connection:
                connection.execute(
                    "DELETE FROM training_plans WHERE id = %s",
                    (plan_id,),
                )

        with psycopg.connect(postgres_test_dsn) as connection:
            with pytest.raises(psycopg.errors.UniqueViolation):
                connection.execute(
                    """
                    UPDATE strength_episode_stages
                    SET generated_training_plan_id = %s
                    WHERE episode_id = %s AND ordinal = 1
                    """,
                    (plan_id, first.episode.id),
                )

        with psycopg.connect(postgres_test_dsn) as connection:
            with pytest.raises(psycopg.errors.ForeignKeyViolation):
                connection.execute(
                    "DELETE FROM wger_exercise WHERE id = %s",
                    (exercise_ids[0],),
                )

        with psycopg.connect(postgres_test_dsn, autocommit=True) as connection:
            connection.execute(
                "DELETE FROM user_profiles WHERE id = %s",
                (second_profile_id,),
            )
            assert connection.execute(
                "SELECT count(*) FROM strength_programme_episodes WHERE profile_id = %s",
                (second_profile_id,),
            ).fetchone()[0] == 0
            assert connection.execute(
                "SELECT count(*) FROM strength_episode_stages WHERE episode_id = %s",
                (second.episode.id,),
            ).fetchone()[0] == 0
            assert connection.execute(
                "SELECT count(*) FROM strength_slot_assignments WHERE episode_id = %s",
                (second.episode.id,),
            ).fetchone()[0] == 0
    finally:
        pool.close()
