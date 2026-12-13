"""Provider-neutral completed history boundary. No raw payloads or plan linkage."""

from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class ObservedSet:
    exercise_ref: str
    kind: str
    reps: int | None
    weight_kg: Decimal | None
    duration_seconds: Decimal | None
    log_ref: str
    set_ref: str
    set_type: str
    side: str | None = None

    @staticmethod
    def kilograms(pounds: Decimal) -> Decimal:
        return pounds * Decimal("0.45359237")

    def __post_init__(self) -> None:
        if not all((self.exercise_ref, self.log_ref, self.set_ref, self.set_type)):
            raise ValueError("Missing set identity or type")
        for value in (self.weight_kg, self.duration_seconds):
            if value is not None and (
                not isinstance(value, Decimal) or not value.is_finite() or value < 0
            ):
                raise ValueError("Invalid measurement")
        if self.reps is not None and (type(self.reps) is not int or self.reps < 0):
            raise ValueError("Invalid repetitions")
        if (self.reps is not None, self.duration_seconds is not None) != {
            "weight_and_reps": (True, False),
            "reps": (True, False),
            "duration": (False, True),
            "reps_and_duration": (True, True),
            "cardio": (False, True),
        }.get(self.kind):
            raise ValueError("Unsupported measurement")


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


@dataclass(frozen=True)
class HistoryWindow:
    profile_id: int
    timezone: str
    start: date
    cutoff: date

    def __post_init__(self) -> None:
        if (
            type(self.profile_id) is not int
            or self.profile_id <= 0
            or self.start > self.cutoff
        ):
            raise ValueError("Invalid workout history scope")
        ZoneInfo(self.timezone)


@dataclass(frozen=True)
class HistoryProof:
    """Independent attestation for a complete window. Only tests can supply one."""

    window: HistoryWindow
    connection_id: UUID
    current_revision: UUID
    final_sessions: frozenset[str]
    fresh: bool
    units_verified: bool


@dataclass(frozen=True)
class ObservedHistory:
    """Descriptive only. A missing read never means an empty training window."""

    window: HistoryWindow
    evidence: WorkoutEvidence | None = None
    proof: HistoryProof | None = None

    def __post_init__(self) -> None:
        evidence = self.evidence
        proof = self.proof
        if evidence is None and proof is None:
            return
        if (
            evidence is None
            or proof is None
            or proof.window != self.window
            or proof.connection_id != evidence.connection_id
            or proof.current_revision != evidence.revision
            or proof.fresh is not True
            or proof.units_verified is not True
            or proof.final_sessions
            != frozenset(w.session_ref for w in evidence.completed)
            or evidence.profile_id != self.window.profile_id
            or evidence.coverage != "complete"
            or evidence.omissions
        ):
            raise ValueError("Unverified history")
        zone = ZoneInfo(self.window.timezone)
        sessions: dict[str, CompletedWorkout] = {}
        for workout in evidence.completed:
            if (
                workout.profile_id != evidence.profile_id
                or workout.connection_id != evidence.connection_id
                or workout.revision != evidence.revision
                or not workout.session_ref
                or not workout.sets
                or workout.performed_at.utcoffset() is None
                or not self.window.start
                <= workout.performed_at.astimezone(zone).date()
                <= self.window.cutoff
            ):
                raise ValueError("Workout outside proven selection")
            sets: dict[tuple[str, str], ObservedSet] = {}
            for item in workout.sets:
                key = (item.log_ref, item.set_ref)
                if sets.setdefault(key, item) != item:
                    raise ValueError("Conflicting set")
            unique = replace(workout, sets=tuple(sets.values()))
            if sessions.setdefault(workout.session_ref, unique) != unique:
                raise ValueError("Conflicting session")
        object.__setattr__(
            self, "evidence", replace(evidence, completed=tuple(sessions.values()))
        )

    def describe(self) -> dict[str, str | int | None]:
        evidence = self.evidence
        return {
            "source": "jefit",
            "start": self.window.start.isoformat(),
            "cutoff": self.window.cutoff.isoformat(),
            "timezone": self.window.timezone,
            "coverage": evidence.coverage if evidence else "unknown",
            "freshness": "verified" if evidence else "unknown",
            "status": ("available" if evidence.completed else "empty")
            if evidence
            else "unavailable",
            "reason": None if evidence else "verification_required",
            "workout_count": len(evidence.completed) if evidence else None,
        }

    def report(self) -> dict[str, str | int | None]:
        items = (
            [item for workout in self.evidence.completed for item in workout.sets]
            if self.evidence
            else []
        )
        repetitions = [item for item in items if item.duration_seconds is None]
        times = [
            item.duration_seconds for item in items if item.duration_seconds is not None
        ]
        loads = [
            item.weight_kg * item.reps
            for item in repetitions
            if item.weight_kg is not None and item.reps is not None
        ]
        volume = sum(loads) if loads and len(loads) == len(repetitions) else None
        return {
            **self.describe(),
            "set_count": len(items) if self.evidence else None,
            "volume_kg_reps": str(volume) if volume is not None else None,
            "duration_seconds": str(sum(times)) if times else None,
        }
