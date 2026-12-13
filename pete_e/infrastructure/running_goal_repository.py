"""PostgreSQL read adapter for profile-scoped running goals."""

from __future__ import annotations

from typing import Any

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from pete_e.domain.running_planner import RunningGoal
from pete_e.infrastructure.postgres_dal import get_pool


class PostgresRunningGoalRepository:
    """Read the authoritative complete running-goal row for a profile."""

    def __init__(self, pool: ConnectionPool | None = None) -> None:
        self.pool = pool or get_pool()

    def get_for_profile(self, profile_id: int) -> RunningGoal | None:
        with self.pool.connection() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    SELECT
                        target_race,
                        race_date,
                        target_time,
                        weight_loss_target_kg
                    FROM profile_running_goals
                    WHERE profile_id = %s
                    """,
                    (profile_id,),
                )
                row = cursor.fetchone()
        return self._goal_from_row(row) if row is not None else None

    @staticmethod
    def _goal_from_row(row: dict[str, Any]) -> RunningGoal:
        return RunningGoal(
            target_race=row.get("target_race"),
            race_date=row.get("race_date"),
            target_time=row.get("target_time"),
            weight_loss_target_kg=(
                float(row["weight_loss_target_kg"])
                if row.get("weight_loss_target_kg") is not None
                else None
            ),
        )


__all__ = ["PostgresRunningGoalRepository"]
