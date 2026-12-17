"""Food label evidence and deterministic quantity calculations."""

from __future__ import annotations

from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from pete_e.domain.nutrition import NutritionValidationError


class Input(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        str_strip_whitespace=True,
        allow_inf_nan=False,
        hide_input_in_errors=True,
    )


Amount = Annotated[float, Field(ge=0.001, le=100000)]
Grams = Annotated[float, Field(ge=0, le=10000)]
ProductId = Annotated[
    str,
    Field(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"),
]


class Nutrients(Input):
    protein_g: Grams
    carbs_g: Grams
    fat_g: Grams
    fiber_g: Grams | None = None
    alcohol_g: Grams | None = None
    estimated_total_calories: float = Field(ge=0, le=50000)


class ProductLabel(Input):
    name: str = Field(min_length=1, max_length=75)
    brand: str = Field(min_length=1, max_length=60)
    barcode: str | None = Field(default=None, pattern=r"^[0-9]{8,14}$")
    pack_size: Amount
    pack_unit: Literal["g", "ml"]
    basis: Literal["100g", "100ml", "serving"]
    serving_size: Amount | None = None
    serving_name: str = Field(default="serving", min_length=1, max_length=24)
    nutrition: Nutrients
    source: Literal["pack", "retailer", "manufacturer"]
    reference: str = Field(default="", max_length=240)
    checked_on: date

    @property
    def gtin(self) -> str | None:
        return self.barcode.zfill(14) if self.barcode else None

    @model_validator(mode="after")
    def check_label(self):
        if self.barcode:
            digits = self.barcode[::-1]
            checksum = sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(digits))
            if len(digits) not in (8, 12, 13, 14) or checksum % 10 or not int(digits):
                raise ValueError("Check the barcode length and check digit.")
        if self.source != "pack" and not self.reference:
            raise ValueError("Give the retailer or manufacturer source.")
        if self.basis != "serving" and self.basis != "100" + self.pack_unit:
            raise ValueError("Nutrition and pack units must match.")
        if self.serving_size is not None and self.serving_size > self.pack_size:
            raise ValueError("A serving cannot exceed the pack size.")
        if self.pack_unit == "g":
            mass = self.serving_size if self.basis == "serving" else 100
            n = self.nutrition
            if (
                mass
                and n.protein_g + n.carbs_g + n.fat_g + (n.alcohol_g or 0) > mass + 1
            ):
                raise ValueError("The macros exceed the weight on the label.")
        return self

    def factor(self, quantity: float, unit: str) -> Decimal:
        amount = Decimal(str(quantity))
        if unit == "serving" and self.basis == "serving":
            return amount
        if self.basis == "serving" and self.serving_size is None:
            raise NutritionValidationError(
                "This label only supports servings. Add the serving size to use other units."
            )
        if unit == "pack":
            amount *= Decimal(str(self.pack_size))
        elif unit == "serving" and self.serving_size:
            amount *= Decimal(str(self.serving_size))
        elif (unit, self.pack_unit) in (("kg", "g"), ("l", "ml")):
            amount *= 1000
        elif unit != self.pack_unit:
            raise NutritionValidationError("Choose a compatible unit for this product.")
        return amount / (
            Decimal(str(self.serving_size)) if self.basis == "serving" else 100
        )


class ProductRef(Input):
    product_id: ProductId
    revision: int = Field(ge=1, le=2147483647)


class EstimateBasis(Input):
    """Explicit, unverified values for a reference portion."""

    quantity: Amount
    unit: str = Field(min_length=1, max_length=24)
    nutrition: Nutrients


class Portion(Input):
    name: str = Field(min_length=1, max_length=100)
    quantity: float = Field(gt=0, le=100000)
    unit: str = Field(min_length=1, max_length=24)
    product: ProductRef | None = None
    estimate: EstimateBasis | None = None

    @model_validator(mode="after")
    def single_source(self):
        if self.product and self.estimate:
            raise ValueError("Choose one source for this ingredient.")
        return self


def _rounded(values):
    return {
        k: None
        if v is None
        else float(v.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
        for k, v in values.items()
    }


def calculate_portions(
    portions: list[Portion], labels: dict[tuple[str, int], ProductLabel]
):
    """Scale from the recorded basis each time. Round totals only after addition."""
    totals = {k: Decimal(0) for k in Nutrients.model_fields}
    rows = []
    if not portions:
        raise NutritionValidationError("Add an ingredient to calculate totals.")
    for item in portions:
        if item.product:
            ref = item.product
            label = labels.get((ref.product_id, ref.revision))
            if label is None:
                raise NutritionValidationError(
                    "Product label unavailable. Choose the product again."
                )
            factor = label.factor(item.quantity, item.unit)
            nutrition = label.nutrition
            name = f"{label.brand} {label.name}"[:100]
        elif item.estimate:
            if item.unit != item.estimate.unit:
                raise NutritionValidationError(
                    "Update the reference portion before changing its unit."
                )
            factor = Decimal(str(item.quantity)) / Decimal(str(item.estimate.quantity))
            nutrition = item.estimate.nutrition
            name = item.name
            label = None
        else:
            raise NutritionValidationError(
                "Choose a product or enter nutrition for each ingredient."
            )
        scaled = {}
        for key, value in nutrition.model_dump().items():
            part = None if value is None else Decimal(str(value)) * factor
            scaled[key] = part
            if part is None:
                totals[key] = None
            elif totals[key] is not None:
                totals[key] += part
        rows.append(
            dict(
                name=name,
                nutrition=_rounded(scaled),
                label=label.model_dump(mode="json") if label else None,
            )
        )
    return dict(totals=_rounded(totals), breakdown=rows)
