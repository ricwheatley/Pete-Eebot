"""API v2 SlotEntry projection and installation-specific unit checks."""

from copy import deepcopy

from pete_e.domain.performance_display import description, sides
from pete_e.domain.provider_connection import ConnectionUnavailable


def _unique(units):
    ids = [u["id"] for u in units]
    if len(ids) != 1 or type(ids[0]) is not int or ids[0] <= 0:
        raise ConnectionUnavailable("Missing or ambiguous Wger performance unit")
    return ids[0]


def bind_units(payload, client, *, replay=False):
    entries = [
        e
        for d in payload["days"]
        for e in d["exercises"]
        if "performance" in (e.get("details") or {})
    ]
    if not entries:
        return
    units = client.get_repetition_units()
    kg = None
    if any(e.get("target_weight_kg") for e in entries):
        kg = _unique(
            u
            for u in client.get_weight_units()
            if u["name"].strip().lower() in {"kg", "kilogram", "kilograms"}
        )
    for entry in entries:
        timed = entry["details"]["performance"]["performance_unit"] == "seconds"
        selected = _unique(
            u
            for u in units
            if (
                u.get("unit_type") == "TIME"
                and type(u.get("multiplier")) is int
                and u["multiplier"] == 1
                if timed
                else u.get("unit_type") == "REPETITIONS"
                and u["name"].strip().lower() in {"repetitions", "reps", "repetition"}
            )
        )
        fields = dict(
            repetition_unit=selected, repetition_rounding="0.01" if timed else "1.00"
        )
        if entry.get("target_weight_kg"):
            fields.update(weight_unit=kg, weight_rounding="0.01")
        if replay:
            if entry.get("units") != fields:
                raise ConnectionUnavailable("Frozen Wger units changed")
        else:
            entry["units"] = fields


def project(payload, client):
    """Split only after readiness and daily adjustments, before freezing."""
    for day in payload["days"]:
        entries = []
        for entry in day["exercises"]:
            details = entry.get("details") or {}
            if "performance" not in details:
                entries.append(entry)
                continue
            for side in sides(details["performance"]):
                item = deepcopy(entry)
                item["side"] = side
                if "duration_seconds" in details:
                    item["duration_seconds"] = details["duration_seconds"]
                label = description(details, item["sets"], item["reps"], side)
                item["comment"] = item["entry_comment"] = " | ".join(
                    filter(None, [label, item.get("comment")])
                )
                entries.append(item)
        day["exercises"] = entries
    bind_units(payload, client)
