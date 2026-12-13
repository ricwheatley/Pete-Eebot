"""An explicit UUID-to-implement assignment per profile, in kilograms."""

from decimal import Decimal
from uuid import UUID


class EquipmentError(ValueError):
    pass


def _kg(value):
    if isinstance(value, bool) or not isinstance(value, (float, int, Decimal)):
        raise EquipmentError("Expected numeric kilograms")
    kg = Decimal(str(value))
    if not kg.is_finite() or not 0 < kg < 10000:
        raise EquipmentError("Kilograms outside supported range")
    return kg


def _units(value):
    units = _kg(value) * 100
    if units != int(units):
        raise EquipmentError("Equipment must use hundredths of a kilogram")
    return int(units)


def _fields(value, *keys):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise EquipmentError(f"Expected fields {keys}")


def _items(values):
    if not isinstance(values, list) or not 1 <= len(values) <= 128:
        raise EquipmentError("Expected 1 to 128 inventory items")
    return values


def choices(spec):
    """Return reachable loads as bits indexed by hundredths of a kg."""
    if not isinstance(spec, dict):
        raise EquipmentError("Expected an equipment object")
    spec = dict(spec)
    if "generation_seconds" in spec:
        seconds = spec.pop("generation_seconds")
        if type(seconds) is not int or not 0 < seconds < 10000:
            raise EquipmentError("Expected positive whole seconds below 10000")
    if "generation_kg" in spec:
        _kg(spec.pop("generation_kg"))
        if spec.get("kind") == "none":
            raise EquipmentError("No external load allowed")
    kind = spec.get("kind")
    if kind == "none":
        _fields(spec, "kind")
        return 0
    if kind in ("dumbbell", "kettlebell"):
        _fields(spec, "kind", "weights")
        weights = [_units(w) for w in _items(spec["weights"])]
        if len(set(weights)) != len(weights):
            raise EquipmentError("Duplicate fixed weight")
        return sum(1 << w for w in weights)
    if kind in ("adjustable_dumbbell", "machine"):
        _fields(spec, "kind", "minimum", "maximum", "increment")
        lo, hi, step = (_units(spec[k]) for k in ("minimum", "maximum", "increment"))
        if lo > hi or (hi - lo) % step:
            raise EquipmentError("Maximum must be reachable from minimum")
        # Geometric series, including both endpoints.
        return ((1 << (hi - lo + step)) - 1) // ((1 << step) - 1) << lo
    if kind != "bar":
        raise EquipmentError("Unsupported equipment kind")
    _fields(spec, "kind", "empty", "symmetric", "plates")
    if type(spec["symmetric"]) is not bool:
        raise EquipmentError("Specify plate symmetry explicitly")
    pair = 2 if spec["symmetric"] else 1
    reachable = 1 << _units(spec["empty"])
    seen = set()
    for plate in _items(spec["plates"]):
        _fields(plate, "kg", "quantity")
        weight = _units(plate["kg"])
        count = plate["quantity"]
        if type(count) is not int or not 1 <= count <= 128 or weight in seen:
            raise EquipmentError("Invalid plate count or duplicate denomination")
        seen.add(weight)
        for _ in range(count // pair):
            reachable |= reachable << (pair * weight)
            if reachable.bit_length() > 1000000:
                raise EquipmentError("Bar capacity exceeds storage precision")
    return reachable


def validate_inventory(document):
    if not isinstance(document, dict) or len(document) > 2048:
        raise EquipmentError("Expected a UUID-keyed inventory")
    for identity, spec in document.items():
        try:
            canonical = str(UUID(identity)) if isinstance(identity, str) else None
        except ValueError as exc:
            raise EquipmentError("Invalid exercise UUID") from exc
        if canonical is None or canonical != identity:
            raise EquipmentError("Expected canonical exercise UUID")
        choices(spec)


def prescribe(spec, calculated):
    target = _kg(calculated) * 100
    bits = choices(spec)
    if not bits:
        raise EquipmentError("No external load allowed")
    floor = int(target)
    lower = (bits & ((1 << (floor + 1)) - 1)).bit_length() - 1
    upper_bits = bits >> (floor + 1)
    if lower < 0 or not upper_bits and target > lower:
        raise EquipmentError("Target outside equipment range")
    if upper_bits:
        upper = floor + (upper_bits & -upper_bits).bit_length()
        if upper - target < target - lower:
            return upper / 100
    return lower / 100


def resolve(inventory, identity, calculated):
    revision, document = inventory
    spec = document.get(identity)
    if not spec:
        raise EquipmentError(f"Missing equipment assignment for exercise {identity}")
    prescribed = prescribe(spec, calculated)
    return dict(
        exercise_uuid=identity,
        revision=revision,
        kind=spec["kind"],
        calculated_kg=str(calculated),
        prescribed_kg=prescribed,
    )


def check_payload(payload, inventory, identities, *, annotate=False):
    """Never rewrite an existing target or derive authority from its audit."""
    for day in payload.get("days", []):
        for entry in day.get("exercises", []):
            weight = entry.get("target_weight_kg")
            identity = identities.get(str(entry.get("exercise")))
            details = entry.get("details") or {}
            rest = details.get("rest_policy", {})
            if rest.get("source") == "exercise" and rest.get("exercise_uuid") != identity:
                raise EquipmentError("Rest override UUID changed")
            if "performance" in details:
                from pete_e.domain.performance_targets import validate_target

                rule = validate_target(
                    details,
                    entry.get("sets"),
                    entry.get("reps"),
                    weight,
                    entry.get("percent_1rm"),
                )
                if str(rule.exercise_uuid) != identity:
                    raise EquipmentError("Performance UUID changed")
                if weight == 0:
                    continue
            if weight is None:
                continue
            audit = resolve(inventory, identity, weight)
            history = (entry.get("details") or {}).get("load_history")
            prior = entry.get("export_load")
            if prior and (
                prior["exercise_uuid"] != identity or prior["kind"] != audit["kind"]
            ):
                raise EquipmentError("Export equipment changed")
            if history and (
                history[-1]["exercise_uuid"] != identity
                or history[-1]["kind"] != audit["kind"]
            ):
                raise EquipmentError("Exercise identity or equipment kind changed")
            if audit["prescribed_kg"] != weight:
                raise EquipmentError(
                    "Stored load is not achievable with current equipment"
                )
            if annotate:
                entry["export_load"] = audit
