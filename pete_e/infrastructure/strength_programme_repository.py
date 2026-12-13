"""PostgreSQL persistence for canonical strength programme episodes."""

from __future__ import annotations

from datetime import date
from typing import Any, Sequence

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from pete_e.domain.strength_programme import (
    StrengthEpisodeStage,
    StrengthEpisodeStatus,
    StrengthProgrammeEpisode,
    StrengthProgrammeState,
    StrengthProgrammeStateConflict,
    StrengthProgrammeTemplate,
    StrengthSlotAssignment,
    StrengthStageKind,
    StrengthStageStatus,
)
from pete_e.infrastructure.postgres_dal import get_pool


StrengthProgrammeRepositoryConflict = StrengthProgrammeStateConflict


class PostgresStrengthProgrammeRepository:
    def __init__(self, pool: ConnectionPool | None = None) -> None:
        self.pool = pool or get_pool()

    def get_active_for_profile(self, profile_id: int) -> StrengthProgrammeState | None:
        with self.pool.connection() as conn:
            row = conn.execute(
                """
                SELECT id
                FROM strength_programme_episodes
                WHERE profile_id = %s AND status = 'active'
                """,
                (profile_id,),
            ).fetchone()
        return self.get_state(int(row[0])) if row else None

    def get_state(self, episode_id: int) -> StrengthProgrammeState:
        with self.pool.connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                return self._read_state(cur, episode_id)

    def create_episode(
        self,
        *,
        profile_id: int,
        template: StrengthProgrammeTemplate,
        start_date: date,
        assignments: Sequence[StrengthSlotAssignment],
        predecessor_episode_id: int | None = None,
    ) -> StrengthProgrammeState:
        self._validate_assignments(template, assignments)
        with self.pool.connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                try:
                    conn.autocommit = False
                    self._lock_profile(cur, profile_id)
                    cur.execute(
                        """
                        SELECT id
                        FROM strength_programme_episodes
                        WHERE profile_id = %s AND status = 'active'
                        FOR UPDATE
                        """,
                        (profile_id,),
                    )
                    active = cur.fetchone()
                    if active:
                        raise StrengthProgrammeRepositoryConflict(
                            f"profile {profile_id} already has active strength episode {active['id']}"
                        )
                    episode_id = self._insert_episode(
                        cur,
                        profile_id=profile_id,
                        template=template,
                        start_date=start_date,
                        assignments=assignments,
                        predecessor_episode_id=predecessor_episode_id,
                    )
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise
        return self.get_state(episode_id)

    def find_plans_for_stage(self, stage_id: int) -> list[dict[str, Any]]:
        with self.pool.connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    """
                    SELECT *
                    FROM training_plans
                    WHERE metadata -> 'strength_lifecycle' ->> 'stage_id' = %s
                    ORDER BY id
                    """,
                    (str(stage_id),),
                )
                return [dict(row) for row in cur.fetchall()]

    def link_stage_plan(
        self,
        *,
        episode_id: int,
        stage_ordinal: int,
        plan_id: int,
        transition_source: str,
        transition_reason: str,
    ) -> StrengthProgrammeState:
        with self.pool.connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                try:
                    conn.autocommit = False
                    cur.execute(
                        """
                        SELECT *
                        FROM strength_programme_episodes
                        WHERE id = %s
                        FOR UPDATE
                        """,
                        (episode_id,),
                    )
                    episode = cur.fetchone()
                    if not episode or episode["status"] != StrengthEpisodeStatus.ACTIVE.value:
                        raise StrengthProgrammeRepositoryConflict(
                            f"strength episode {episode_id} is not active"
                        )
                    cur.execute(
                        """
                        SELECT *
                        FROM strength_episode_stages
                        WHERE episode_id = %s
                        ORDER BY ordinal
                        FOR UPDATE
                        """,
                        (episode_id,),
                    )
                    stages = cur.fetchall()
                    target = next(
                        (row for row in stages if int(row["ordinal"]) == stage_ordinal),
                        None,
                    )
                    if target is None:
                        raise StrengthProgrammeRepositoryConflict(
                            f"strength episode {episode_id} is missing stage {stage_ordinal}"
                        )
                    if target["generated_training_plan_id"] is not None:
                        if int(target["generated_training_plan_id"]) != plan_id:
                            raise StrengthProgrammeRepositoryConflict(
                                f"stage {target['id']} is already linked to another plan"
                            )
                        self._validate_plan_identity(
                            cur,
                            plan_id=plan_id,
                            profile_id=int(episode["profile_id"]),
                            episode_id=episode_id,
                            stage_id=int(target["id"]),
                            stage_ordinal=stage_ordinal,
                        )
                        conn.commit()
                        return self._read_state(cur, episode_id)
                    if target["status"] != StrengthStageStatus.PENDING.value:
                        raise StrengthProgrammeRepositoryConflict(
                            f"stage {target['id']} is not pending generation"
                        )

                    self._validate_plan_identity(
                        cur,
                        plan_id=plan_id,
                        profile_id=int(episode["profile_id"]),
                        episode_id=episode_id,
                        stage_id=int(target["id"]),
                        stage_ordinal=stage_ordinal,
                    )
                    active_stages = [
                        row
                        for row in stages
                        if row["status"] == StrengthStageStatus.ACTIVE.value
                    ]
                    if stage_ordinal == 0:
                        if active_stages:
                            raise StrengthProgrammeRepositoryConflict(
                                "assessment stage cannot activate after another stage"
                            )
                    else:
                        previous = next(
                            (
                                row
                                for row in stages
                                if int(row["ordinal"]) == stage_ordinal - 1
                            ),
                            None,
                        )
                        if (
                            previous is None
                            or previous["status"] != StrengthStageStatus.ACTIVE.value
                            or previous["generated_training_plan_id"] is None
                            or len(active_stages) != 1
                        ):
                            raise StrengthProgrammeRepositoryConflict(
                                f"stage {stage_ordinal} is not the next active transition"
                            )
                        cur.execute(
                            """
                            UPDATE strength_episode_stages
                            SET status = 'completed',
                                completed_at = now(),
                                updated_at = now(),
                                transition_source = %s,
                                transition_reason = %s
                            WHERE id = %s
                            """,
                            (
                                transition_source,
                                transition_reason,
                                int(previous["id"]),
                            ),
                        )
                    cur.execute(
                        """
                        UPDATE strength_episode_stages
                        SET status = 'active',
                            generated_training_plan_id = %s,
                            activated_at = now(),
                            updated_at = now(),
                            transition_source = %s,
                            transition_reason = %s
                        WHERE id = %s
                        """,
                        (
                            plan_id,
                            transition_source,
                            transition_reason,
                            int(target["id"]),
                        ),
                    )
                    cur.execute(
                        "UPDATE strength_programme_episodes SET updated_at = now() WHERE id = %s",
                        (episode_id,),
                    )
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise
        return self.get_state(episode_id)

    def complete_and_create_successor(
        self,
        *,
        episode_id: int,
        template: StrengthProgrammeTemplate,
        successor_start_date: date,
        assignments: Sequence[StrengthSlotAssignment],
        transition_source: str,
        transition_reason: str,
    ) -> StrengthProgrammeState:
        self._validate_assignments(template, assignments)
        with self.pool.connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                try:
                    conn.autocommit = False
                    cur.execute(
                        """
                        SELECT *
                        FROM strength_programme_episodes
                        WHERE id = %s
                        FOR UPDATE
                        """,
                        (episode_id,),
                    )
                    episode = cur.fetchone()
                    if not episode:
                        raise StrengthProgrammeRepositoryConflict(
                            f"strength episode {episode_id} does not exist"
                        )
                    cur.execute(
                        """
                        SELECT id
                        FROM strength_programme_episodes
                        WHERE predecessor_episode_id = %s
                        """,
                        (episode_id,),
                    )
                    existing_successor = cur.fetchone()
                    if existing_successor:
                        conn.commit()
                        return self._read_state(cur, int(existing_successor["id"]))
                    if episode["status"] != StrengthEpisodeStatus.ACTIVE.value:
                        raise StrengthProgrammeRepositoryConflict(
                            f"strength episode {episode_id} cannot be completed again"
                        )
                    cur.execute(
                        """
                        SELECT *
                        FROM strength_episode_stages
                        WHERE episode_id = %s
                        ORDER BY ordinal
                        FOR UPDATE
                        """,
                        (episode_id,),
                    )
                    stages = cur.fetchall()
                    final_stage = next(
                        (row for row in stages if int(row["ordinal"]) == 3),
                        None,
                    )
                    if (
                        final_stage is None
                        or final_stage["status"] != StrengthStageStatus.ACTIVE.value
                        or final_stage["generated_training_plan_id"] is None
                    ):
                        raise StrengthProgrammeRepositoryConflict(
                            "only an active generated Block 3 may complete an episode"
                        )
                    cur.execute(
                        """
                        UPDATE strength_episode_stages
                        SET status = 'completed',
                            completed_at = now(),
                            updated_at = now(),
                            transition_source = %s,
                            transition_reason = %s
                        WHERE id = %s
                        """,
                        (
                            transition_source,
                            transition_reason,
                            int(final_stage["id"]),
                        ),
                    )
                    cur.execute(
                        """
                        UPDATE strength_programme_episodes
                        SET status = 'completed',
                            completed_at = now(),
                            updated_at = now()
                        WHERE id = %s
                        """,
                        (episode_id,),
                    )
                    successor_id = self._insert_episode(
                        cur,
                        profile_id=int(episode["profile_id"]),
                        template=template,
                        start_date=successor_start_date,
                        assignments=assignments,
                        predecessor_episode_id=episode_id,
                    )
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise
        return self.get_state(successor_id)

    @staticmethod
    def _lock_profile(cur: Any, profile_id: int) -> None:
        cur.execute("SELECT id FROM user_profiles WHERE id = %s FOR UPDATE", (profile_id,))
        if not cur.fetchone():
            raise StrengthProgrammeRepositoryConflict(
                f"profile {profile_id} does not exist"
            )

    def _read_state(self, cur: Any, episode_id: int) -> StrengthProgrammeState:
        cur.execute(
            "SELECT * FROM strength_programme_episodes WHERE id = %s",
            (episode_id,),
        )
        episode_row = cur.fetchone()
        if not episode_row:
            raise StrengthProgrammeRepositoryConflict(
                f"strength episode {episode_id} does not exist"
            )
        cur.execute(
            """
            SELECT *
            FROM strength_episode_stages
            WHERE episode_id = %s
            ORDER BY ordinal
            """,
            (episode_id,),
        )
        stage_rows = cur.fetchall()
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

    def _insert_episode(
        self,
        cur: Any,
        *,
        profile_id: int,
        template: StrengthProgrammeTemplate,
        start_date: date,
        assignments: Sequence[StrengthSlotAssignment],
        predecessor_episode_id: int | None,
    ) -> int:
        cur.execute(
            """
            INSERT INTO strength_programme_episodes (
                profile_id,
                template_key,
                template_version,
                start_date,
                predecessor_episode_id
            )
            VALUES (%s, %s, %s, %s, %s)
            RETURNING id
            """,
            (
                profile_id,
                template.key,
                template.version,
                start_date,
                predecessor_episode_id,
            ),
        )
        episode_id = int(cur.fetchone()["id"])
        for definition in template.stages:
            cur.execute(
                """
                INSERT INTO strength_episode_stages (
                    episode_id,
                    ordinal,
                    stage_kind,
                    block_number,
                    planned_start_date,
                    duration_weeks
                )
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (
                    episode_id,
                    definition.ordinal,
                    definition.kind.value,
                    definition.block_number,
                    template.planned_stage_start(start_date, definition.ordinal),
                    definition.duration_weeks,
                ),
            )
        for assignment in assignments:
            cur.execute(
                """
                INSERT INTO strength_slot_assignments (
                    episode_id,
                    slot_key,
                    exercise_id,
                    programmed_difficulty,
                    difficulty_cap_used,
                    selection_policy_version,
                    candidate_pool_hash,
                    eligible_candidate_count
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    episode_id,
                    assignment.slot_key,
                    assignment.exercise_id,
                    assignment.programmed_difficulty,
                    assignment.difficulty_cap_used,
                    assignment.selection_policy_version,
                    assignment.candidate_pool_hash,
                    assignment.eligible_candidate_count,
                ),
            )
        return episode_id

    @staticmethod
    def _validate_plan_identity(
        cur: Any,
        *,
        plan_id: int,
        profile_id: int,
        episode_id: int,
        stage_id: int,
        stage_ordinal: int,
    ) -> None:
        cur.execute(
            """
            SELECT id, profile_id, is_active, metadata
            FROM training_plans
            WHERE id = %s
            FOR UPDATE
            """,
            (plan_id,),
        )
        plan = cur.fetchone()
        if not plan or not bool(plan["is_active"]):
            raise StrengthProgrammeRepositoryConflict(
                f"generated plan {plan_id} is missing or inactive"
            )
        if plan.get("profile_id") is None or int(plan["profile_id"]) != profile_id:
            raise StrengthProgrammeRepositoryConflict(
                f"generated plan {plan_id} is not owned by profile {profile_id}"
            )
        metadata = plan.get("metadata") or {}
        identity = metadata.get("strength_lifecycle") if isinstance(metadata, dict) else None
        expected = {
            "episode_id": episode_id,
            "stage_id": stage_id,
            "stage_ordinal": stage_ordinal,
        }
        if not isinstance(identity, dict) or any(
            int(identity.get(key, -1)) != value for key, value in expected.items()
        ):
            raise StrengthProgrammeRepositoryConflict(
                f"generated plan {plan_id} lifecycle metadata does not match stage {stage_id}"
            )

    @staticmethod
    def _validate_assignments(
        template: StrengthProgrammeTemplate,
        assignments: Sequence[StrengthSlotAssignment],
    ) -> None:
        expected = {slot.key for slot in template.slots}
        actual = {assignment.slot_key for assignment in assignments}
        if actual != expected or len(assignments) != len(expected):
            raise StrengthProgrammeRepositoryConflict(
                "strength episode requires one assignment for every semantic slot"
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
