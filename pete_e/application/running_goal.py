"""Canonical read boundary for the transitional running-goal representation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from pete_e.domain.command_target import current_target
from pete_e.domain.evidence_provenance import (
    AthleteReference,
    InputProvenance,
    EvidenceSource,
)
from pete_e.domain.running_planner import RunningGoal


class RunningGoalRepository(Protocol):
    """Read the complete current running-goal record owned by one profile."""

    def get_for_profile(self, profile_id: int) -> RunningGoal | None: ...


@dataclass(frozen=True, slots=True)
class ResolvedRunningGoal:
    """Effective legacy running goal and its lightweight source description."""

    running_goal: RunningGoal
    provenance: InputProvenance


class RunningGoalResolver:
    """Resolve one complete goal without merging persisted and settings fields."""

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

        target = current_target()
        if target is not None and target.profile_id != athlete_ref.profile_id:
            raise ValueError("Running goal is outside the command target")
        if athlete_ref.profile_id is not None and self._repository is not None:
            persisted = self._repository.get_for_profile(athlete_ref.profile_id)
            if persisted is not None:
                return ResolvedRunningGoal(
                    running_goal=persisted,
                    provenance=InputProvenance(
                        source=EvidenceSource.PERSISTED_RUNNING_GOAL,
                        available=True,
                        detail="complete persisted running-goal row for athlete profile",
                        record_count=1,
                    ),
                )
        if athlete_ref.profile_id is not None:
            return ResolvedRunningGoal(
                running_goal=RunningGoal(),
                provenance=InputProvenance(
                    source=EvidenceSource.MISSING_UNAVAILABLE,
                    available=False,
                    detail="No owned running goal available",
                    record_count=0,
                ),
            )
        return ResolvedRunningGoal(
            running_goal=running_goal_from_settings(self._settings),
            provenance=InputProvenance(
                source=EvidenceSource.LEGACY_SETTINGS,
                available=True,
                detail="athlete profile has no persisted ID; using settings",
                record_count=None,
            ),
        )


def running_goal_from_settings(settings_source: object) -> RunningGoal:
    """Build the legacy fallback for a settings-only profile."""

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
