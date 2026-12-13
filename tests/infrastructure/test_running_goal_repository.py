from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock

from pete_e.domain.running_planner import RunningGoal
from pete_e.infrastructure.running_goal_repository import (
    PostgresRunningGoalRepository,
)


def _pool_with_cursor(cursor: MagicMock) -> MagicMock:
    pool = MagicMock()
    connection = MagicMock()
    pool.connection.return_value.__enter__.return_value = connection
    connection.cursor.return_value.__enter__.return_value = cursor
    return pool


def test_persisted_goal_round_trip_mapping_is_profile_scoped() -> None:
    cursor = MagicMock()
    cursor.fetchone.return_value = {
        "target_race": "half_marathon",
        "race_date": date(2027, 3, 14),
        "target_time": "01:38:00",
        "weight_loss_target_kg": 4.5,
    }
    repository = PostgresRunningGoalRepository(pool=_pool_with_cursor(cursor))

    goal = repository.get_for_profile(73)

    assert goal == RunningGoal(
        target_race="half_marathon",
        race_date=date(2027, 3, 14),
        target_time="01:38:00",
        weight_loss_target_kg=4.5,
    )
    sql, params = cursor.execute.call_args.args
    assert "FROM profile_running_goals" in sql
    assert "WHERE profile_id = %s" in sql
    assert params == (73,)


def test_missing_profile_goal_returns_none() -> None:
    cursor = MagicMock()
    cursor.fetchone.return_value = None
    repository = PostgresRunningGoalRepository(pool=_pool_with_cursor(cursor))

    assert repository.get_for_profile(73) is None


def test_nullable_row_is_a_present_complete_goal() -> None:
    cursor = MagicMock()
    cursor.fetchone.return_value = {
        "target_race": None,
        "race_date": None,
        "target_time": None,
        "weight_loss_target_kg": None,
    }
    repository = PostgresRunningGoalRepository(pool=_pool_with_cursor(cursor))

    assert repository.get_for_profile(73) == RunningGoal()
