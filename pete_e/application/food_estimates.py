"""Explicit native estimation, outside the consumption transaction."""

from base64 import b64decode
from hashlib import sha256
from typing import Annotated, Literal, Callable

from pydantic import Field, TypeAdapter, ValidationError

from pete_e.application.ai_service import AIService, MealEstimate
from pete_e.application.exceptions import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    DataAccessError,
)
from pete_e.application.food import Add, Command, FoodService, Meal, Portion


class Analyse(Command):
    action: Literal["estimate", "suggest"]
    description: str = Field(default="", max_length=4096, repr=False)
    jpeg: str | None = Field(default=None, max_length=4 * 1024 * 1024, repr=False)


class UploadCheck(Command):
    """Bounded synthetic data only. Never route a check to the provider."""

    action: Literal["upload_check"]
    padding: str = Field(
        pattern="^A+$", min_length=1, max_length=224 * 1024, repr=False
    )


ESTIMATE_COMMAND = TypeAdapter(
    Annotated[Analyse | UploadCheck, Field(discriminator="action")]
)


def meal_from_estimate(estimate: MealEstimate, *, photo: bool = False) -> Meal:
    items = estimate.ingredients
    if estimate.confidence == "low" or not items:
        raise BadRequestError(
            "Nothing logged. I couldn’t identify the food. Try another photo up close "
            "or add a hint like “one bagel” before choosing the same photo again."
            if photo
            else "Nothing logged. Try a simple food name and quantity, like “one small "
            "milk chocolate”. A weight or brand is optional."
        )
    if any(
        item.protein_g + item.carbs_g + item.fat_g > item.grams + 1 for item in items
    ):
        raise BadRequestError("These portions need checking. Enter the meal manually.")
    try:
        # Sum portions locally. The nutrition domain calculates kcal from the macros.
        return Meal(
            meal_label=", ".join(item.name for item in items)[:80],
            ingredients=[
                Portion(name=item.name[:100], quantity=item.grams, unit="g")
                for item in items
            ],
            protein_g=round(sum(item.protein_g for item in items), 2),
            carbs_g=round(sum(item.carbs_g for item in items), 2),
            fat_g=round(sum(item.fat_g for item in items), 2),
            confidence=estimate.confidence,
        )
    except ValidationError:
        raise BadRequestError("Could not validate the estimated ingredients.") from None


def analyse(command: Analyse, ai: AIService, resolve: Callable[[], FoodService]):
    food = resolve()
    if food.scope != command.scope or not ai.allows_food(food.profile_id):
        raise ForbiddenError("Estimation is unavailable for this profile.")
    digest = sha256(command.model_dump_json().encode()).hexdigest()
    request_id = food.analysis_id(command.event_id)
    with food.repository.session(food.profile_id, write=True) as session:
        receipt = session.receipt(command.event_id)
        if receipt:
            if receipt.pop("request_hash") != digest:
                raise ConflictError("Request ID already used.")
            return receipt
        if session.analysis(request_id):
            raise DataAccessError("Already submitted. Check the receipt.")
    try:
        image = (
            b64decode(command.jpeg, validate=True) if command.jpeg is not None else None
        )
    except ValueError:
        raise BadRequestError("Invalid photograph.") from None
    result = ai.estimate(
        food.profile_id, command.description, image=image, request_id=request_id
    )
    if result.status == "ledger_unavailable":
        raise DataAccessError("Could not verify this estimate.")
    if result.status != "success" or not isinstance(result.value, MealEstimate):
        errors = {
            "invalid_image": "Nothing logged. Try another photo in good light.",
            "limited": "AI spending limit reached. Nothing logged. Saved meals still work.",
            "unavailable": (
                "The AI service didn’t return an estimate. Nothing logged. "
                "Pete has set aside budget because the cost is unknown."
            ),
        }
        raise BadRequestError(
            errors.get(result.status, "Estimate unavailable. No meal was logged.")
        )
    meal = meal_from_estimate(result.value, photo=image is not None)
    # Recheck the current session and assignment after a potentially slow external request.
    current = resolve()
    if food.scope != current.scope:
        raise ForbiddenError("Your active profile changed. No meal was logged.")
    if command.action == "suggest":
        return {"meal": meal.model_dump(), "assumptions": result.value.assumptions}
    estimate = dict(
        source="photo_estimate" if image else "text_estimate",
        request_id=str(request_id),
        **result.value.model_dump(),
    )
    entry = Add(action="add", event_id=command.event_id, scope=command.scope, meal=meal)
    return current._persist(entry, digest, estimate=estimate)
