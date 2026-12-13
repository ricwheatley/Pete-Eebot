"""Versioned policy and immutable state for the strength programme lifecycle."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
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


class StrengthSlotRole(str, Enum):
    ASSISTANCE = "assistance"
    CORE = "core"


class StrengthProgrammeStateConflict(RuntimeError):
    """Persisted lifecycle state cannot be changed unambiguously."""


@dataclass(frozen=True, slots=True)
class StrengthStageDefinition:
    ordinal: int
    kind: StrengthStageKind
    duration_weeks: int
    block_number: int | None = None


@dataclass(frozen=True, slots=True)
class StrengthSlotDefinition:
    key: str
    lift_code: str
    role: StrengthSlotRole
    position: int


@dataclass(frozen=True, slots=True)
class StrengthProgrammeTemplate:
    """Code-owned policy for one immutable programme template version."""

    key: str
    version: int
    stages: tuple[StrengthStageDefinition, ...]
    slots: tuple[StrengthSlotDefinition, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "stages", tuple(self.stages))
        object.__setattr__(self, "slots", tuple(self.slots))
        if not self.key.strip() or self.version < 1:
            raise ValueError("strength programme template identity must be stable")
        if tuple(stage.ordinal for stage in self.stages) != (0, 1, 2, 3):
            raise ValueError("strength programme template must define stages 0 through 3")
        if tuple(stage.duration_weeks for stage in self.stages) != (1, 4, 4, 4):
            raise ValueError("strength programme template must span 1+4+4+4 weeks")
        if len({slot.key for slot in self.slots}) != len(self.slots):
            raise ValueError("strength programme slot keys must be unique")

    @property
    def duration_weeks(self) -> int:
        return sum(stage.duration_weeks for stage in self.stages)

    def planned_stage_start(self, episode_start: date, ordinal: int) -> date:
        if ordinal not in range(len(self.stages)):
            raise ValueError(f"unknown strength stage ordinal {ordinal}")
        elapsed_weeks = sum(
            stage.duration_weeks for stage in self.stages if stage.ordinal < ordinal
        )
        return episode_start + timedelta(weeks=elapsed_weeks)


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


class CalendarStrengthStageTransitionPolicy:
    """Stage 3's intentionally calendar-only transition rule."""

    trigger_weekday = 6  # Sunday

    def is_eligible(
        self,
        stage: StrengthEpisodeStage,
        reference_date: date,
    ) -> bool:
        if stage.status is not StrengthStageStatus.ACTIVE:
            return False
        days_into_stage = (reference_date - stage.planned_start_date).days
        if days_into_stage < 0:
            return False
        week_in_stage = (days_into_stage // 7) + 1
        return (
            week_in_stage >= stage.duration_weeks
            and reference_date.weekday() == self.trigger_weekday
        )


def _slot_definitions() -> tuple[StrengthSlotDefinition, ...]:
    definitions: list[StrengthSlotDefinition] = []
    for lift_code in ("bench", "squat", "ohp", "deadlift"):
        definitions.extend(
            (
                StrengthSlotDefinition(
                    key=f"{lift_code}.assistance.1",
                    lift_code=lift_code,
                    role=StrengthSlotRole.ASSISTANCE,
                    position=1,
                ),
                StrengthSlotDefinition(
                    key=f"{lift_code}.assistance.2",
                    lift_code=lift_code,
                    role=StrengthSlotRole.ASSISTANCE,
                    position=2,
                ),
                StrengthSlotDefinition(
                    key=f"{lift_code}.core",
                    lift_code=lift_code,
                    role=StrengthSlotRole.CORE,
                    position=1,
                ),
            )
        )
    return tuple(definitions)


PETE_531_STRENGTH_TEMPLATE = StrengthProgrammeTemplate(
    key="pete-531-strength",
    version=1,
    stages=(
        StrengthStageDefinition(
            ordinal=0,
            kind=StrengthStageKind.ASSESSMENT,
            duration_weeks=1,
        ),
        StrengthStageDefinition(
            ordinal=1,
            kind=StrengthStageKind.FIVE_THREE_ONE_BLOCK,
            duration_weeks=4,
            block_number=1,
        ),
        StrengthStageDefinition(
            ordinal=2,
            kind=StrengthStageKind.FIVE_THREE_ONE_BLOCK,
            duration_weeks=4,
            block_number=2,
        ),
        StrengthStageDefinition(
            ordinal=3,
            kind=StrengthStageKind.FIVE_THREE_ONE_BLOCK,
            duration_weeks=4,
            block_number=3,
        ),
    ),
    slots=_slot_definitions(),
)


__all__ = [
    "CalendarStrengthStageTransitionPolicy",
    "PETE_531_STRENGTH_TEMPLATE",
    "StrengthEpisodeStage",
    "StrengthEpisodeStatus",
    "StrengthProgrammeEpisode",
    "StrengthProgrammeState",
    "StrengthProgrammeStateConflict",
    "StrengthProgrammeTemplate",
    "StrengthSlotAssignment",
    "StrengthSlotDefinition",
    "StrengthSlotRole",
    "StrengthStageDefinition",
    "StrengthStageKind",
    "StrengthStageStatus",
]
