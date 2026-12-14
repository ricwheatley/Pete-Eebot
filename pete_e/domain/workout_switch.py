"""Offline source selection. A fence never grants provider authority."""

from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from pete_e.domain.command_target import current_target
from pete_e.domain.workout_evidence import (
    CompletedWorkout,
    ObservedHistory,
    SavedActivity,
)


@dataclass(frozen=True)
class WorkoutSwitch:
    profile_id: int
    boundary: datetime
    source_zone: str
    rolled_back: bool = False

    @property
    def first_day(self) -> date:
        if self.boundary.utcoffset() is None:
            raise ValueError("An instant is required")
        wall = self.boundary.astimezone(timezone.utc).astimezone(
            ZoneInfo(self.source_zone)
        )
        if (
            wall.time() != time.min
            or wall.replace(fold=0).utcoffset() != wall.replace(fold=1).utcoffset()
        ):
            raise ValueError("Expected an unambiguous source midnight")
        return wall.date()

    @property
    def last_wger_day(self) -> date:
        return self.first_day - timedelta(days=1)

    def partition(
        self, history: ObservedHistory
    ) -> tuple[ObservedHistory, tuple[CompletedWorkout, ...]]:
        """Split independently proven sessions. Excluded sessions stay review-only."""
        if (history.window.profile_id, history.window.timezone) != (
            self.profile_id,
            self.source_zone,
        ):
            raise ValueError("Incompatible history")
        if isinstance(history, SavedActivity):
            if self.rolled_back or history.window.start < self.first_day:
                return ObservedHistory(history.window), history.saved
            return history, ()
        evidence = history.evidence
        proof = history.proof
        if evidence is None or proof is None:
            return history, ()
        if self.rolled_back or history.window.cutoff < self.first_day:
            return ObservedHistory(history.window), evidence.completed
        boundary = self.boundary.astimezone(timezone.utc)
        eligible = tuple(
            w
            for w in evidence.completed
            if w.performed_at.astimezone(timezone.utc) >= boundary
        )
        review = tuple(w for w in evidence.completed if w not in eligible)
        window = replace(
            history.window, start=max(history.window.start, self.first_day)
        )
        return ObservedHistory(
            window,
            replace(evidence, completed=eligible),
            replace(
                proof,
                window=window,
                final_sessions=frozenset(w.session_ref for w in eligible),
            ),
        ), review


def fenced() -> bool:
    target = current_target()
    return target is not None and "workout_phase" in target.actor


def reporting_allowed() -> bool:
    target = current_target()
    return not fenced() or bool(target and str(target.actor.get("workout_phase")).startswith("jefit:"))


def switch_for(source: object, profile_id: int | None) -> WorkoutSwitch | None:
    reader = getattr(source, "get_workout_switch", None)
    if profile_id is None or not callable(reader):
        return None
    switch = reader(profile_id)
    if switch is not None and (
        not isinstance(switch, WorkoutSwitch) or switch.profile_id != profile_id
    ):
        raise ValueError("Invalid workout fence")
    return switch


def require_programming(source: object = None, profile_id: int | None = None) -> None:
    if fenced() or switch_for(source, profile_id):
        raise ValueError("Local strength programming is disabled while JEFIT manages training")
