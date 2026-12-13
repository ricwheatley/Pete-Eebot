"""Canonical read boundary for the transitional running-goal representation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from pete_e.domain.plan_generation_context import (
    AthleteReference,
    PlanGenerationInputProvenance,
    PlanGenerationSource,
)
from pete_e.domain.running_planner import RunningGoal


class RunningGoalRepository(Protocol):
    """Read the complete current running-goal record owned by one profile."""

    def get_for_profile(self, profile_id: int) -> RunningGoal | None: ...


@dataclass(frozen=True, slots=True)
class ResolvedRunningGoal:
    """Effective legacy running goal and its lightweight source description."""

    running_goal: RunningGoal
    provenance: PlanGenerationInputProvenance


class RunningGoalResolver:
    """Resolve one complete goal without merging persisted and settings fields.

    ``RunningGoal`` remains a transitional input to the current planner. It is
    not the final goal/outcome portfolio or athlete model.
    """

    def __init__(
        self,
        *,
        settings_source: object,
        repository: RunningGoalRepository | None = None,
    ) -> None:
        self._settings = settings_source
        self._repository = repository

    def resolve(self, athlete_ref: AthleteReference) -> ResolvedRunningGoal:
        """Prefer the profile row and never merge its nullable fields."""

        if athlete_ref.profile_id is not None and self._repository is not None:
            persisted = self._repository.get_for_profile(athlete_ref.profile_id)
            if persisted is not None:
                return ResolvedRunningGoal(
                    running_goal=persisted,
                    provenance=PlanGenerationInputProvenance(
                        source=PlanGenerationSource.PERSISTED_RUNNING_GOAL,
                        available=True,
                        detail="complete persisted running-goal row for athlete profile",
                        record_count=1,
                    ),
                )
            detail = (
                "no persisted running-goal row for athlete profile; "
                "using global settings fallback"
            )
            record_count = 0
        elif athlete_ref.profile_id is None:
            detail = (
                "athlete profile has no persisted ID; using global settings fallback"
            )
            record_count = None
        else:
            detail = (
                "running-goal repository is unavailable; using global settings fallback"
            )
            record_count = None

        from pete_e.domain.command_target import current_target
        if current_target() is not None:
            return ResolvedRunningGoal(
                running_goal=RunningGoal(),
                provenance=PlanGenerationInputProvenance(
                    source=PlanGenerationSource.MISSING_UNAVAILABLE,
                    available=False,
                    detail="No owned running goal available for this command",
                    record_count=0,
                ),
            )
        return ResolvedRunningGoal(
            running_goal=running_goal_from_settings(self._settings),
            provenance=PlanGenerationInputProvenance(
                source=PlanGenerationSource.LEGACY_SETTINGS,
                available=True,
                detail=detail,
                record_count=record_count,
            ),
        )


def running_goal_from_settings(settings_source: object) -> RunningGoal:
    """Build the exact settings-backed goal used by the Stage 1 assembler."""

    return RunningGoal(
        target_race=getattr(settings_source, "RUNNING_TARGET_RACE", "marathon"),
        race_date=getattr(settings_source, "RUNNING_RACE_DATE", None),
        target_time=getattr(settings_source, "RUNNING_TARGET_TIME", None),
        weight_loss_target_kg=getattr(
            settings_source,
            "RUNNING_WEIGHT_LOSS_TARGET_KG",
            None,
        ),
    )


__all__ = [
    "ResolvedRunningGoal",
    "RunningGoalRepository",
    "RunningGoalResolver",
    "running_goal_from_settings",
]
