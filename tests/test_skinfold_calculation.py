"""Reference calculations and strict measurement validation."""

from datetime import date
from uuid import uuid4

import pytest
from pydantic import ValidationError

from pete_e.application.body_measurements import Reading, age_on, body_fat
from pete_e.application.exceptions import BadRequestError


def test_jackson_pollock_three_site_siri_and_birthday():
    birth = date(1984, 5, 2)
    assert age_on(birth, date(2024, 5, 1)) == 39
    assert age_on(birth, date(2024, 5, 2)) == 40
    assert age_on(None, date(2024, 5, 2)) is None
    assert body_fat("men", dict(chest=12, abdomen=20, thigh=16), 40) == 15.6
    assert body_fat("women", dict(triceps=12, suprailiac=20, thigh=16), 40) == 20.7


@pytest.mark.parametrize(
    "folds,age",
    [
        (dict(chest=12, abdomen=20), 40),
        (dict(triceps=12, suprailiac=20, thigh=16), 40),
        (dict(chest=100, abdomen=100, thigh=99), 40),
        (dict(chest=12, abdomen=20, thigh=16), 17),
    ],
)
def test_reject_incomplete_wrong_or_out_of_range_sites(folds, age):
    with pytest.raises(BadRequestError):
        body_fat("men", folds, age)


@pytest.mark.parametrize(
    "value", [0, -4, 310, 1.21, float("nan"), float("inf"), True, "92"]
)
def test_reject_invalid_measurements(value):
    with pytest.raises(ValidationError):
        Reading(
            event_id=uuid4(),
            scope="a" * 64,
            day=date.today(),
            revision=0,
            tape_cm={"waist": value},
            skinfolds_mm={},
        )
