"""Shared performance labels and physical entry count."""

from collections.abc import Mapping
from typing import Any


def sides(rule: Mapping[str, Any]) -> tuple[str | None, ...]:
    if rule.get("laterality") == "unilateral" and (
        rule.get("performance_unit") == "seconds"
        or rule.get("repetition_interpretation") == "per_side"
    ):
        return ("left", "right")
    return (None,)


def description(
    details: Mapping[str, Any], sets: object, reps: object, side: str | None = None
) -> str:
    rule = details["performance"]
    amount = (
        f"{details['duration_seconds']} s"
        if rule["performance_unit"] == "seconds"
        else f"{reps} reps"
    )
    label = side or ("left and right" if len(sides(rule)) == 2 else rule["laterality"])
    interpretation = rule["repetition_interpretation"]
    suffix = {"per_side": " per side", "total": " total"}.get(interpretation, "")
    return f"{sets} x {amount}{suffix} ({label})"
