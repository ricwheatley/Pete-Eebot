"""Synthetic labels. No retailer data or network clients."""

from datetime import date

import pytest
from pydantic import ValidationError

from pete_e.domain.food_products import (
    ProductLabel,
    ProductRef,
    Portion,
    EstimateBasis,
    Nutrients,
    calculate_portions,
)
from pete_e.domain.nutrition import NutritionValidationError

VALUES = Nutrients(
    protein_g=10, carbs_g=12.35, fat_g=3, fiber_g=1, estimated_total_calories=125
)
LABEL = ProductLabel(
    name="Synthetic cereal",
    brand="Fixture",
    basis="100g",
    pack_unit="g",
    pack_size=400,
    serving_size=40,
    source="pack",
    checked_on=date(2026, 1, 1),
    nutrition=VALUES,
    barcode="2000000000008",
)
REF = ProductRef(product_id="00000000-0000-4000-8000-000000000001", revision=1)
KEY = (REF.product_id, 1)


def portion(quantity, unit="g", ref=REF):
    return Portion(name="untrusted", quantity=quantity, unit=unit, product=ref)


@pytest.mark.parametrize(
    "qty,unit", [(100, "g"), (0.1, "kg"), (0.25, "pack"), (2.5, "serving")]
)
def test_same_quantity_in_multiple_units(qty, unit):
    result = calculate_portions([portion(qty, unit)], {KEY: LABEL})
    assert result["totals"] == VALUES.model_dump()
    assert result["breakdown"][0]["name"] == "Fixture Synthetic cereal"
    assert result["breakdown"][0]["label"]["checked_on"] == "2026-01-01"


def test_volume_serving_and_missing_conversions():
    label = LABEL.model_copy(update={"basis": "100ml", "pack_unit": "ml"})
    assert label.factor(0.2, "l") == 2
    assert label.factor(200, "ml") == 2
    with pytest.raises(NutritionValidationError):
        label.factor(200, "g")
    serving = label.model_copy(update={"basis": "serving"})
    assert serving.factor(80, "ml") == 2 and serving.factor(1, "pack") == 10
    serving = serving.model_copy(update={"serving_size": None})
    assert serving.factor(1.5, "serving") == 1.5
    with pytest.raises(NutritionValidationError):
        serving.factor(1, "pack")


@pytest.mark.parametrize(
    "change",
    [
        {"barcode": "2000000000009"},
        {"barcode": "00000000"},
        {"barcode": "123456789"},
        {"source": "retailer"},
        {"source": "ai"},
        {"pack_unit": "ml"},
        {"serving_size": 500},
        {"pack_size": 0},
        {"nutrition": VALUES.model_copy(update={"fat_g": 99})},
        {"checked_by": 1},
        {"pack_size": float("nan")},
    ],
)
def test_reject_invalid_or_unattributed_labels(change):
    with pytest.raises(ValidationError):
        ProductLabel.model_validate(LABEL.model_dump() | change)


def test_round_only_after_summing_and_keep_unknowns():
    result = calculate_portions([portion(1)] * 3, {KEY: LABEL})
    assert result["totals"]["carbs_g"] == 0.37
    assert result["totals"]["alcohol_g"] is None
    assert result["totals"]["estimated_total_calories"] == 3.75
    estimate = EstimateBasis(
        unit="slice", quantity=2, nutrition=VALUES.model_copy(update={"fiber_g": None})
    )
    slice_ = Portion(name="Sample", unit="slice", quantity=1, estimate=estimate)
    mixed = calculate_portions([portion(50), slice_], {KEY: LABEL})
    assert mixed["totals"]["protein_g"] == 10 and mixed["totals"]["fiber_g"] is None
    assert mixed["breakdown"][1]["label"] is None
    with pytest.raises(NutritionValidationError):
        calculate_portions([slice_.model_copy(update={"unit": "g"})], {})
    with pytest.raises(NutritionValidationError):
        calculate_portions([portion(50), portion(10, ref=None)], {KEY: LABEL})
