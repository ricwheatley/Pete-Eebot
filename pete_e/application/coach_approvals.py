"""The separate owner console command. The reporting principal has no command path."""

from datetime import date as Date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from pete_e.domain.coach_calendar import Calendar

Label = Annotated[str, Field(min_length=1, max_length=120)]
Number = Annotated[float, Field(strict=True, ge=0, le=100000, allow_inf_nan=False)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Schedule(Input):
    kind: Literal["schedule"]
    revision: int
    effective: Date
    anchor: Date
    weeks: int = Field(ge=1, le=52)
    rest_offsets: list[Annotated[int, Field(strict=True, ge=0)]] = Field(
        default_factory=list, max_length=364
    )
    offsets: dict[Label, Annotated[int, Field(strict=True, ge=0)]] = Field(
        min_length=1, max_length=366
    )


class Link(Input):
    original: Date
    session_id: UUID
    revision: int


class Move(Link):
    kind: Literal["move"]
    to: Date


class Substitute(Link):
    kind: Literal["substitute"]
    replacement: Label


class Outcome(Link):
    kind: Literal["outcome"]
    outcome: Literal["completed", "not_completed", "unknown"]
    performed_on: Date | None = None


class Targets(Input):
    kind: Literal["targets"]
    effective: Date
    ranges: dict[
        Literal["calories_est", "protein_g", "fat_g", "carbs_g", "fiber_g"], tuple[Number, Number]
    ]


class Complete(Input):
    kind: Literal["complete"]
    date: Date
    complete: bool = Field(strict=True)


class CheckIn(Input):
    kind: Literal["check_in"]
    date: Date
    check_in: Literal["well", "fatigue", "pain", "illness", "unknown"]


class Wear(Input):
    kind: Literal["wear"]
    date: Date
    wear: Literal["partial", "full", "unknown"]


class Delivery(Input):
    kind: Literal["delivery"]
    by: str = Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")


class Restriction(Input):
    kind: Literal["restriction"]
    start: Date
    end: Date
    restriction: Label


class Priority(Input):
    kind: Literal["priority"]
    priority: Label


class Benchmark(Input):
    kind: Literal["benchmark"]
    date: Date
    metric: Label
    value: Number
    unit: str = Field(min_length=1, max_length=24)


class Approval(Input):
    request_id: UUID
    approved: bool = Field(strict=True)
    event: (
        Schedule
        | Move
        | Substitute
        | Outcome
        | Targets
        | Complete
        | CheckIn
        | Wear
        | Delivery
        | Restriction
        | Priority
        | Benchmark
    ) = Field(discriminator="kind")

    @field_validator("approved")
    @classmethod
    def require_approval(cls, value):
        if not value:
            raise ValueError("Approval required")
        return value


def validate_event(event, today, revisions, events, current):
    doc = event.model_dump(mode="json")
    if getattr(event, "date", today) > today or getattr(event, "effective", today) < today:
        raise ValueError("Invalid date")
    if isinstance(event, Targets) and any(lo > hi for lo, hi in event.ranges.values()):
        raise ValueError("Inverted range")
    if isinstance(event, Restriction) and not today <= event.start <= event.end:
        raise ValueError("Invalid period")
    if isinstance(event, Schedule):
        if not current or not revisions or event.revision != revisions[-1]["revision"]:
            raise ValueError("Refresh schedule")
        ids = {str(d["id"]) for d in revisions[-1]["routine"].get("days", [])}
        if (
            event.anchor.weekday()
            or not event.offsets.keys() <= ids
            or set(event.rest_offsets).intersection(event.offsets.values())
            or max([*event.offsets.values(), *event.rest_offsets]) >= 7 * event.weeks
        ):
            raise ValueError("Invalid cycle")
    if isinstance(event, Link):
        calendar = Calendar(revisions, events, today, current)
        ref = str(event.session_id)
        history = calendar.links.get((event.original.isoformat(), ref), [])
        day = next(
            (Date.fromisoformat(e["to"]) for e in reversed(history) if e["kind"] == "move"),
            event.original,
        )
        slot = next((s for s in calendar.day(day)["sessions"] if s["session_id"] == ref), None)
        if not slot or slot["revision"] != event.revision:
            raise ValueError("Unknown prescription")
        if isinstance(event, Outcome):
            if (
                day > today
                or (event.outcome == "completed") != (event.performed_on is not None)
                or (event.performed_on and event.performed_on > today)
            ):
                raise ValueError("Invalid outcome")
        elif (
            not current
            or day < today
            or slot["outcome"] != "unknown"
            or getattr(event, "to", today) < today
        ):
            raise ValueError("Closed prescription")
        if not history:
            doc["snapshot"] = slot
    return doc
