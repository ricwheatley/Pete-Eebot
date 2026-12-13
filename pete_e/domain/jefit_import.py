"""Synthetic source-day bounds and conservative revision comparison."""

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from pete_e.domain.command_target import date_in_zone

MAX_DAYS = 366


def bounds(start, end, zone):
    if (
        type(start) is not date
        or type(end) is not date
        or not 0 <= (end - start).days < MAX_DAYS
        or end == date.max
    ):
        raise ValueError("Expected 1–366 source dates")
    tz = ZoneInfo(zone)
    instants = []
    for day in (start, end + timedelta(days=1)):
        wall = datetime.combine(day, time.min, tz)
        if wall.utcoffset() != wall.replace(fold=1).utcoffset():
            raise ValueError("Ambiguous or absent midnight")
        instants.append(wall.astimezone(timezone.utc).timestamp())
    return tuple(instants)


def window(
    zone,
    *,
    mode,
    now=None,
    start=None,
    end=None,
    initial_days=90,
    daily_days=7,
    weekly_days=30,
):
    """Resolve once at selection. Retries consume only the retained dates."""
    if mode != "range":
        sizes = {"initial": initial_days, "daily": daily_days, "weekly": weekly_days}
        size = sizes.get(mode)
        if (
            start is not None
            or end is not None
            or type(size) is not int
            or not 1 <= size <= MAX_DAYS
        ):
            raise ValueError("Invalid JEFIT overlap")
        end = date_in_zone(zone, now)
        start = end - timedelta(days=size - 1)
    bounds(start, end, zone)
    return {"start": start.isoformat(), "end": end.isoformat()}


def reconcile(history, rows, lower, upper):
    """Compare against all variants. No date has verified coverage to invalidate."""
    issues = {"cache_unverified", "hidden_logs_possible"}
    seen = {(row["id"], row["local_id"]): row for row in rows}
    for (old,) in history:
        stamp = old.get("date")
        new = seen.get((old["id"], old["local_id"]))
        if new is None:
            if type(stamp) is int and lower <= stamp < upper:
                issues.add("missing_session")
            continue
        if old != new:
            issues.add("revision_uncertain")
        if stamp != new["date"]:
            issues.add("possible_move")
        if {log["local_id"] for log in old.get("logs") or []} - {
            log["local_id"] for log in new["logs"]
        }:
            issues.add("missing_log")
    return issues
