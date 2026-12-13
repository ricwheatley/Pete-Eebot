"""Provider-neutral completed history boundary. No raw payloads or plan linkage."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID


@dataclass(frozen=True)
class ObservedSet:
    exercise_ref: str
    kind: str
    reps: int | None
    weight_kg: Decimal | None
    duration_seconds: Decimal | None


@dataclass(frozen=True)
class CompletedWorkout:
    profile_id: int
    connection_id: UUID
    revision: UUID
    session_ref: str
    performed_at: datetime
    sets: tuple[ObservedSet, ...]


@dataclass(frozen=True)
class WorkoutEvidence:
    profile_id: int
    connection_id: UUID
    revision: UUID
    coverage: str
    omissions: tuple[str, ...]
    completed: tuple[CompletedWorkout, ...]
