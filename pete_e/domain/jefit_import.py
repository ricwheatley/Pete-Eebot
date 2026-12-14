"""Calendar source-day bounds and conservative revision comparison."""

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


# These block automatic selection even with an advancing provider clock.
CONFLICTS = {
    "identity_conflict",
    "possible_move",
    "missing_log",
    "missing_set",
    "edit_regression",
    "edit_tie",
    "tree_conflict",
}


def _canonical(row):
    return {
        **row,
        "logs": {
            log["local_id"]: {
                **log,
                "log_sets": {
                    item["local_id"]: item for item in log.get("log_sets") or []
                },
            }
            for log in row.get("logs") or []
        },
    }


def _compare(old, new):
    before, after = _canonical(old), _canonical(new)
    if before == after:
        return set()
    issues = {"revision_uncertain"}
    if old.get("date") != new["date"]:
        issues.add("possible_move")
    stamp = old.get("edit_time")
    if type(stamp) is not int or stamp > new["edit_time"]:
        issues.add("edit_regression")
    elif stamp == new["edit_time"]:
        issues.add("edit_tie")
    if old.get("unit_system") != new.get("unit_system"):
        issues.add("tree_conflict")
    for key, log in before["logs"].items():
        other = after["logs"].get(key)
        if not other:
            issues.add("missing_log")
            continue
        if any(
            log.get(field) != other.get(field)
            for field in ("exercise_id", "record_type", "unit_system", "date")
        ):
            issues.add("tree_conflict")
        left, right = log["log_sets"], other["log_sets"]
        # Complete ID regeneration is compatible only with the same indexed
        # structure. A mixture of surviving and lost identities needs review.
        if left.keys() - right.keys():
            if left.keys() & right.keys() or {
                s.get("index") for s in left.values()
            } != {s["index"] for s in right.values()}:
                issues.add("missing_set")
        for identity in left.keys() & right.keys():
            if left[identity].get("index") != right[identity]["index"]:
                issues.add("tree_conflict")
    return issues


def reconcile(history, rows, lower, upper):
    """Compare whole revisions, never union child identities across saves."""
    issues = {"cache_unverified", "hidden_logs_possible"}
    seen = {(row["id"], row["local_id"]): row for row in rows}
    globals_seen = {key[0] for key in seen}
    locals_seen = {key[1] for key in seen}
    for (old,) in history:
        stamp = old.get("date")
        new = seen.get((old["id"], old["local_id"]))
        if new is None:
            if old["id"] in globals_seen or old["local_id"] in locals_seen:
                issues.add("identity_conflict")
            if type(stamp) is int and lower <= stamp < upper:
                issues.add("missing_session")
            continue
        issues.update(_compare(old, new))
    return issues
