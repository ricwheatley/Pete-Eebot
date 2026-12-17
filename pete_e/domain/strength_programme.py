"""Immutable historical strength programme records and persisted identities."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum


class StrengthEpisodeStatus(str, Enum):
    ACTIVE = "active"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class StrengthStageStatus(str, Enum):
    PENDING = "pending"
    ACTIVE = "active"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class StrengthStageKind(str, Enum):
    ASSESSMENT = "assessment"
    FIVE_THREE_ONE_BLOCK = "531_block"


class StrengthProgrammeStateConflict(RuntimeError):
    """Persisted lifecycle state cannot be changed unambiguously."""


@dataclass(frozen=True, slots=True)
class StrengthProgrammeEpisode:
    id: int
    profile_id: int
    template_key: str
    template_version: int
    start_date: date
    status: StrengthEpisodeStatus
    predecessor_episode_id: int | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    completed_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class StrengthEpisodeStage:
    id: int
    episode_id: int
    ordinal: int
    kind: StrengthStageKind
    block_number: int | None
    planned_start_date: date
    duration_weeks: int
    status: StrengthStageStatus
    generated_training_plan_id: int | None = None
    transition_source: str | None = None
    transition_reason: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    activated_at: datetime | None = None
    completed_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class StrengthSlotAssignment:
    slot_key: str
    exercise_id: int
    programmed_difficulty: int | None
    difficulty_cap_used: int
    selection_policy_version: str
    candidate_pool_hash: str
    eligible_candidate_count: int
    episode_id: int | None = None
    assigned_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class StrengthProgrammeState:
    episode: StrengthProgrammeEpisode
    stages: tuple[StrengthEpisodeStage, ...]
    assignments: tuple[StrengthSlotAssignment, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "stages", tuple(self.stages))
        object.__setattr__(self, "assignments", tuple(self.assignments))

    @property
    def current_stage(self) -> StrengthEpisodeStage | None:
        active = [
            stage for stage in self.stages if stage.status is StrengthStageStatus.ACTIVE
        ]
        if len(active) > 1:
            raise ValueError("strength episode has more than one active stage")
        return active[0] if active else None

    def stage(self, ordinal: int) -> StrengthEpisodeStage:
        for stage in self.stages:
            if stage.ordinal == ordinal:
                return stage
        raise ValueError(f"strength episode is missing stage {ordinal}")

    def assignment_map(self) -> dict[str, StrengthSlotAssignment]:
        return {assignment.slot_key: assignment for assignment in self.assignments}


__all__ = [
    "StrengthEpisodeStage",
    "StrengthEpisodeStatus",
    "StrengthProgrammeEpisode",
    "StrengthProgrammeState",
    "StrengthProgrammeStateConflict",
    "StrengthSlotAssignment",
    "StrengthStageKind",
    "StrengthStageStatus",
]
