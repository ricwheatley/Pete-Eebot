"""Immutable execution identity, separate from coaching evidence and defaults."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, Callable, Iterator
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class CommandTarget:
    id: str
    profile_id: int
    actor: dict[str, Any]
    operation: str
    parameters: dict[str, Any]
    timezone_name: str
    local_date: date
    connections: dict[str, str]
    recipients: tuple[str, ...]
    initial_plan_id: int | None = None


_execution: ContextVar[CommandTarget | None] = ContextVar(
    "command_target", default=None
)


def current_target() -> CommandTarget | None:
    return _execution.get()


@contextmanager
def target_scope(target: CommandTarget) -> Iterator[CommandTarget]:
    token = _execution.set(target)
    try:
        yield target
    finally:
        _execution.reset(token)


def local_today(fallback: Callable[[], date] = date.today) -> date:
    target = current_target()
    return target.local_date if target else fallback()


def date_in_zone(zone: str, now: datetime | None = None) -> date:
    instant = now or datetime.now(timezone.utc)
    if instant.tzinfo is None:
        raise ValueError("An aware execution instant is required")
    return instant.astimezone(ZoneInfo(zone)).date()


_delivery_slot: ContextVar[str | None] = ContextVar(
    "command_delivery_slot", default=None
)


def current_delivery_slot() -> str | None:
    return _delivery_slot.get()


@contextmanager
def delivery_slot(key: str | None) -> Iterator[None]:
    token = _delivery_slot.set(key or current_delivery_slot())
    try:
        yield
    finally:
        _delivery_slot.reset(token)
