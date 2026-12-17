"""Read retained strength programme episodes without changing their lifecycle."""

from __future__ import annotations

from typing import Any

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from pete_e.domain.strength_programme import (
    StrengthEpisodeStage,
    StrengthEpisodeStatus,
    StrengthProgrammeEpisode,
    StrengthProgrammeState,
    StrengthProgrammeStateConflict,
    StrengthSlotAssignment,
    StrengthStageKind,
    StrengthStageStatus,
)
from pete_e.infrastructure.postgres_dal import PostgresDal, get_pool


StrengthProgrammeRepositoryConflict = StrengthProgrammeStateConflict


class PostgresStrengthProgrammeRepository:
    def __init__(self, pool: ConnectionPool | None = None) -> None:
        self.pool = pool or get_pool()

    def get_active_for_profile(self, profile_id: int) -> StrengthProgrammeState | None:
        return self._lookup(profile_id, None)

    def get_for_profile(
        self, profile_id: int, episode_id: int
    ) -> StrengthProgrammeState | None:
        """Read a historical episode by persisted owner, including cancelled episodes."""
        if type(episode_id) is not int or episode_id <= 0:
            raise ValueError("A persisted episode ID is required")
        return self._lookup(profile_id, episode_id)

    def _lookup(
        self, profile_id: int, episode_id: int | None
    ) -> StrengthProgrammeState | None:
        PostgresDal._require_profile_id(profile_id)
        with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """SELECT * FROM strength_programme_episodes WHERE profile_id=%s
                   AND CASE WHEN %s::bigint IS NULL THEN status='active' ELSE id=%s END""",
                (profile_id, episode_id, episode_id),
            )
            row = cur.fetchone()
            return self._read_state(cur, row) if row else None

    def _read_state(
        self, cur: Any, episode_row: dict[str, Any]
    ) -> StrengthProgrammeState:
        episode_id = episode_row["id"]
        cur.execute(
            """
            SELECT s.*, p.profile_id AS plan_owner
            FROM strength_episode_stages s
            LEFT JOIN training_plans p ON p.id=s.generated_training_plan_id
            WHERE episode_id = %s
            ORDER BY ordinal
            """,
            (episode_id,),
        )
        stage_rows = cur.fetchall()
        if any(
            row["generated_training_plan_id"] is not None
            and row["plan_owner"] != episode_row["profile_id"]
            for row in stage_rows
        ):
            raise StrengthProgrammeRepositoryConflict(
                "Stage and plan ownership disagree"
            )
        cur.execute(
            """
            SELECT *
            FROM strength_slot_assignments
            WHERE episode_id = %s
            ORDER BY slot_key
            """,
            (episode_id,),
        )
        assignment_rows = cur.fetchall()
        return StrengthProgrammeState(
            episode=self._episode_from_row(episode_row),
            stages=tuple(self._stage_from_row(row) for row in stage_rows),
            assignments=tuple(
                self._assignment_from_row(row) for row in assignment_rows
            ),
        )

    @staticmethod
    def _episode_from_row(row: dict[str, Any]) -> StrengthProgrammeEpisode:
        return StrengthProgrammeEpisode(
            id=int(row["id"]),
            profile_id=int(row["profile_id"]),
            template_key=str(row["template_key"]),
            template_version=int(row["template_version"]),
            start_date=row["start_date"],
            status=StrengthEpisodeStatus(str(row["status"])),
            predecessor_episode_id=(
                int(row["predecessor_episode_id"])
                if row.get("predecessor_episode_id") is not None
                else None
            ),
            created_at=row.get("created_at"),
            updated_at=row.get("updated_at"),
            completed_at=row.get("completed_at"),
        )

    @staticmethod
    def _stage_from_row(row: dict[str, Any]) -> StrengthEpisodeStage:
        return StrengthEpisodeStage(
            id=int(row["id"]),
            episode_id=int(row["episode_id"]),
            ordinal=int(row["ordinal"]),
            kind=StrengthStageKind(str(row["stage_kind"])),
            block_number=(
                int(row["block_number"])
                if row.get("block_number") is not None
                else None
            ),
            planned_start_date=row["planned_start_date"],
            duration_weeks=int(row["duration_weeks"]),
            status=StrengthStageStatus(str(row["status"])),
            generated_training_plan_id=(
                int(row["generated_training_plan_id"])
                if row.get("generated_training_plan_id") is not None
                else None
            ),
            transition_source=row.get("transition_source"),
            transition_reason=row.get("transition_reason"),
            created_at=row.get("created_at"),
            updated_at=row.get("updated_at"),
            activated_at=row.get("activated_at"),
            completed_at=row.get("completed_at"),
        )

    @staticmethod
    def _assignment_from_row(row: dict[str, Any]) -> StrengthSlotAssignment:
        return StrengthSlotAssignment(
            episode_id=int(row["episode_id"]),
            slot_key=str(row["slot_key"]),
            exercise_id=int(row["exercise_id"]),
            programmed_difficulty=(
                int(row["programmed_difficulty"])
                if row.get("programmed_difficulty") is not None
                else None
            ),
            difficulty_cap_used=int(row["difficulty_cap_used"]),
            selection_policy_version=str(row["selection_policy_version"]),
            candidate_pool_hash=str(row["candidate_pool_hash"]),
            eligible_candidate_count=int(row["eligible_candidate_count"]),
            assigned_at=row.get("assigned_at"),
        )


__all__ = [
    "PostgresStrengthProgrammeRepository",
    "StrengthProgrammeRepositoryConflict",
]
