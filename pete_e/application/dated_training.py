"""Read the same retained JEFIT revisions and approvals as the coaching reports."""

from contextlib import nullcontext
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from pete_e.domain.coach_calendar import Calendar, Record
from pete_e.domain.workout_switch import WorkoutSwitch, switch_for


@dataclass(frozen=True)
class _Profile:
    id: int
    timezone: str


def training_calendar(
    dal: Any, profile: Any, switch: WorkoutSwitch | None, local: datetime
) -> tuple[Record, Calendar, list[Record]]:
    status = dal.jefit_status(profile.id)
    if switch and (
        switch.rolled_back
        or switch.source_zone != profile.timezone
        or status.get("zone", profile.timezone) != profile.timezone
        or status.get("profile_id", profile.id) != profile.id
    ):
        status = {"state": "unavailable", "routine_state": "unavailable"}
    elif switch and status.get("state") in {
        "disconnected",
        "expired",
        "not activated",
        "access denied",
        "unavailable",
    }:
        # Keep session sync diagnostics separate from prescription authority.
        status = {
            **status,
            "routine": None,
            "routine_synced": None,
            "routine_state": "unavailable",
        }
    revisions, events = dal.coach_evidence(profile, status, local)
    current = (
        switch is not None
        and status.get("routine_state") == "current"
        and bool(status.get("routine"))
    )
    calendar = Calendar(
        revisions,
        events,
        local.date(),
        current,
        first_day=switch.first_day if switch else None,
    )
    return status, calendar, events


@dataclass(frozen=True)
class DatedTraining:
    status: dict[str, Any]
    calendar: Calendar

    def day(self, when: date) -> Record:
        # A historical report can still describe past evidence when today's
        # routine is stale. A live preview must never prescribe from it.
        slot = (
            self.calendar.day(when) if self.calendar.current else Calendar.unknown(when)
        )
        sessions = []
        for session in slot["sessions"]:
            if session["substitution"]:
                session = {**session, "name": session["substitution"], "exercises": []}
            sessions.append(session)
        return {
            **slot,
            "sessions": sessions,
            "moved_out": [
                {key: s[key] for key in ("session_id", "original", "scheduled")}
                for s in slot["moved_out"]
            ],
            "provisional": when > self.calendar.today and slot["status"] != "unknown",
        }

    def days(self, start: date, count: int = 7) -> list[Record]:
        return [self.day(start + timedelta(days=i)) for i in range(count)]

    def preview(self, start: date, count: int) -> Record:
        return {
            "columns": [],
            "rows": [],
            "current_routine": self.status.get("routine")
            if self.calendar.current
            else None,
            "jefit_status": self.status.get("state", "unavailable"),
            "routine_state": self.status.get("routine_state"),
            "jefit_schedule": self.days(start, count),
        }


def read_training(
    dal: Any, profile_id: int | None, *, now: datetime | None = None
) -> DatedTraining | None:
    """Only an absent fence permits legacy selection. Never fall back on errors."""
    if profile_id is None or not callable(getattr(dal, "get_workout_switch", None)):
        return None
    snapshot = getattr(dal, "coach_snapshot", None)
    with snapshot() if callable(snapshot) else nullcontext(dal) as reader:
        switch = switch_for(reader, profile_id)
        if switch is None:
            return None
        profile = _Profile(profile_id, switch.source_zone)
        local = (now or datetime.now(timezone.utc)).astimezone(
            ZoneInfo(profile.timezone)
        )
        try:
            status, calendar, _ = training_calendar(reader, profile, switch, local)
        except (OSError, RuntimeError, AttributeError, KeyError, ValueError, TypeError):
            status = {"state": "unavailable", "routine_state": "unavailable"}
            calendar = Calendar([], [], local.date(), False)
        return DatedTraining(status, calendar)


def describe(day: Record) -> str:
    labels = []
    for slot in day["sessions"]:
        label = slot["name"] or "Scheduled session"
        if slot["substitution"]:
            label += " (substitution)"
        if slot["original"] != slot["scheduled"]:
            label += f" (moved from {slot['original']})"
        labels.append(label)
    if not labels:
        labels.append("Rest" if day["status"] == "rest" else "Schedule unknown")
    labels.extend(f"Moved to {s['scheduled']}" for s in day["moved_out"])
    return " · ".join(labels)
