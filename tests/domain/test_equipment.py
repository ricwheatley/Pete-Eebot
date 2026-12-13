from decimal import Decimal
from uuid import uuid4

import pytest

from pete_e.domain.equipment import (
    EquipmentError,
    prescribe,
    validate_inventory,
    check_payload,
)
from pete_e.cli.equipment import unique_object

BAR = dict(
    kind="bar",
    empty=20,
    symmetric=True,
    plates=[dict(kg=5, quantity=2), dict(kg=1.25, quantity=5)],
)


@pytest.mark.parametrize(
    "spec, target, expected",
    [
        (BAR, 33, 32.5),
        (BAR, 33.75, 32.5),
        (BAR, 33.751, 35),
        (BAR, 27.5, 25),
        (BAR, 20, 20),
        (dict(BAR, symmetric=False), 21.25, 21.25),
        (dict(kind="dumbbell", weights=[12, 8, 10]), 9, 8),
        (dict(kind="kettlebell", weights=[8, 16, 24]), 14, 16),
        (
            dict(kind="adjustable_dumbbell", minimum=2, maximum=20, increment=0.25),
            Decimal("4.125"),
            4,
        ),
        (dict(kind="machine", minimum=3, maximum=23, increment=5), 10.6, 13),
    ],
)
def test_achievable(spec, target, expected):
    assert prescribe(spec, target) == expected


@pytest.mark.parametrize(
    "spec",
    [
        dict(BAR, symmetric="true"),
        dict(BAR, plates=[dict(kg=1, quantity=True)]),
        dict(BAR, plates=BAR["plates"] * 2),
        dict(BAR, plates=[]),
        dict(BAR, empty=0),
        dict(kind="machine", minimum=2, maximum=10, increment=3),
        dict(kind="dumbbell", weights=[1, 1.0]),
        dict(kind="kettlebell", weights=[0.001]),
        dict(kind="none", weights=[2]),
        [BAR, BAR],
        dict(kind="unknown"),
    ],
)
def test_reject_bad_inventory(spec):
    with pytest.raises(EquipmentError):
        validate_inventory({str(uuid4()): spec})


@pytest.mark.parametrize(
    "value", [None, False, -1, 0, 19, 36.25, float("inf"), float("nan"), "33"]
)
def test_never_clamp_or_coerce(value):
    with pytest.raises(EquipmentError):
        prescribe(BAR, value)


def test_ambiguous_unassigned_none_and_unknown():
    key = str(uuid4())
    with pytest.raises(ValueError):
        unique_object([(key, BAR), (key, BAR)])
    entry = dict(exercise=12, target_weight_kg=None)
    payload = dict(days=[dict(exercises=[entry])])
    for spec in ({}, {key: dict(kind="none")}, {key: BAR}):
        check_payload(payload, (1, spec), {"12": key})
        entry["target_weight_kg"] = 33
        with pytest.raises(EquipmentError):
            check_payload(payload, (1, spec), {"12": key})
        entry["target_weight_kg"] = None
