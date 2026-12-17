from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date
from typing import Any, Dict, Optional


class PlanRepository(ABC):
    """Abstract interface for plan-related persistence operations."""

    @abstractmethod
    def get_latest_training_maxes(self) -> Dict[str, Optional[float]]:
        """Return the latest recorded training max values by lift name."""

    @abstractmethod
    def save_full_plan(self, plan_dict: Dict[str, Any]) -> int:
        """Atomically replace the active plan and return the new integer ID.

        Implementations preserve the legacy plan dictionary contract and
        propagate validation, mapping, and persistence failures to the caller.
        """

    def save_full_plan_for_profile(
        self,
        profile_id: int,
        plan_dict: Dict[str, Any],
    ) -> int:
        """Persist a plan in one explicit profile-owned active lane."""

        raise NotImplementedError("profile-owned plan persistence is unavailable")

    def get_exercise_difficulty_cap(
        self, as_of_date: date | None = None, *, profile_id: int | None = None
    ) -> Dict[str, Any]:
        """Return the currently allowed exercise difficulty cap."""

        return {
            "current_cap": 2,
            "source": "repository-default",
            "evidence": {"available": False},
        }
