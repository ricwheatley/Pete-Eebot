"""JEFIT v2 current-routine read model. Only applicable set fields are targets."""

from datetime import datetime, timezone
from decimal import Decimal
from pete_e.domain.workout_evidence import ObservedSet


def _ordered(items):
    if not isinstance(items, list):
        raise ValueError("Missing routine collection")
    return sorted(
        items,
        key=lambda item: (
            item.get("week") or 0,
            item.get("index", item.get("sort_order", 0)),
        ),
    )


def _target(item, fields, rest):
    parts = []
    for field, unit in (
        ("reps", "reps"),
        ("weight_lbs", "kg"),
        ("duration", "s"),
        ("distance", "distance"),
        ("calories", "kcal"),
    ):
        if field not in fields or item.get(field) is None:
            continue
        n = Decimal(str(item[field]))
        if not n.is_finite() or not 0 <= n <= 1000000:
            raise ValueError("Invalid prescription")
        if field == "weight_lbs":
            n = ObservedSet.kilograms(n).quantize(Decimal("0.01"))
        parts.append(f"{n:f} {unit}")
    rest = item.get("rest_time", rest)
    if rest is not None:
        parts.append(f"{rest} s rest")
    if item.get("type") and item["type"] != "default":
        parts.insert(0, item["type"])
    return " · ".join(parts)


def routine_view(body, account):
    plan = body["data"]
    if plan is None or plan == []:
        return {}
    if not plan.get("id") or not plan.get("name"):
        raise ValueError("Missing routine identity")
    if "user_id" in plan and str(plan["user_id"]) != account:
        raise ValueError("Routine owner mismatch")
    days = []
    for day in _ordered(plan["days"]):
        if str(day.get("user_id", plan.get("user_id"))) != account:
            raise ValueError("Routine owner mismatch")
        exercises = []
        for row in _ordered(day["day_exercises"]):
            if str(row.get("user_id", account)) != account:
                raise ValueError("Exercise owner mismatch")
            detail = row.get("exercise") or {}
            # A routine row uses a numeric key while its expanded exercise
            # and session logs use namespaced, zero-padded public IDs.
            key = row.get("exercise_id")
            public = detail.get("id")
            if type(key) is int and type(row.get("is_system_exercise")) is bool:
                prefix = "d" if row["is_system_exercise"] else "u"
                key = f"{prefix}_{key:012d}"
            if public and key and public != key:
                raise ValueError("Exercise identity mismatch")
            fields = row.get("applicable_set_fields") or []
            exercises.append(
                dict(
                    name=detail.get("name") or detail.get("id") or row["exercise_id"],
                    ref=row.get("id"),
                    exercise_id=public or key,
                    muscle=detail.get("main_body_part") or row.get("body_part"),
                    instructions=row.get("instructions") or detail.get("instructions"),
                    kind=detail.get("input_format"),
                    targets=[
                        _target(item, fields, row.get("rest_time"))
                        for item in _ordered(row["sets"])
                    ],
                )
            )
        days.append(
            dict(
                name=day.get("name"),
                id=day["id"],
                week=day.get("week"),
                index=day.get("index"),
                weekday=day.get("day_of_week"),
                rest=day.get("rest_day"),
                exercises=exercises,
            )
        )
    updated = plan.get("last_updated")
    return dict(
        name=plan["name"],
        id=plan["id"],
        focus=plan.get("focus"),
        difficulty=plan.get("difficulty"),
        description=plan.get("description"),
        days=days,
        days_per_week=plan.get("days_per_week"),
        indexing=plan.get("day_indexing_style"),
        updated=datetime.fromtimestamp(updated, timezone.utc).isoformat()
        if updated
        else None,
    )


def daily_slot(local, routine):
    """First local slot. Round-trip a skipped hour through UTC to the valid instant."""
    target = local.replace(hour=1, minute=5 if routine else 0, fold=0)
    return target.astimezone(timezone.utc).astimezone(local.tzinfo)
