"""Per-occurrence rest. A main override never crosses into warm-ups."""

from uuid import UUID
from pete_e.domain import schedule_rules

GROUPS = {"main", "warmup", "assistance", "core", "mobility", "conditioning"}


def validate(groups, overrides):
    if not isinstance(overrides, dict) or len(overrides) > 2048:
        raise ValueError("Expected at most 2048 exercise overrides")
    for key, values in overrides.items():
        if not isinstance(key, str) or str(UUID(key)) != key or not values:
            raise ValueError("Expected canonical UUID and nonempty rest override")
    for mapping in (groups, *overrides.values()):
        if not isinstance(mapping, dict) or mapping.keys() - GROUPS:
            raise ValueError("Invalid rest groups")
        if any(type(s) is not int or not 0 <= s <= 1800 for s in mapping.values()):
            raise ValueError("Expected integer rest seconds from 0 to 1800")


def resolve(group, week, identity, groups, overrides):
    if group not in GROUPS:
        raise ValueError("Invalid rest group")
    override = overrides.get(identity, {})
    if group in override:
        return override[group], "exercise"
    if group in groups:
        return groups[group], "profile"
    if group in {"mobility", "conditioning"}:
        return None, "default"
    return (
        60 if group == "warmup" else schedule_rules.rest_seconds_for(group, week)
    ), "default"


def rest_label(details):
    policy = (details or {}).get("rest_policy")
    return f"Rest {policy['seconds']} s" if policy else ""
