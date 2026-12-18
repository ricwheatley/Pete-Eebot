"""Native food commands. Authority and local dates come from the browser session."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from hashlib import sha256
import json
from typing import Annotated, Literal
from uuid import UUID, uuid5, NAMESPACE_URL
from zoneinfo import ZoneInfo

from pydantic import Field, TypeAdapter, ValidationError

from pete_e.application.exceptions import (
    BadRequestError,
    ConflictError,
    DataAccessError,
    NotFoundError,
)
from pete_e.application.nutrition_service import NutritionService
from pete_e.domain.nutrition import (
    build_nutrition_log_record,
    NutritionValidationError,
    estimate_calories,
)
from pete_e.domain.profile import UserProfile
from pete_e.domain.food_products import (
    Input,
    EstimateBasis,
    Nutrients,
    Portion,
    ProductId,
    ProductLabel,
    calculate_portions,
)

Slot = Literal["breakfast", "lunch"]


class Meal(Input):
    meal_label: str = Field(min_length=1, max_length=80)
    ingredients: list[Portion] = Field(max_length=40)
    protein_g: float | None = None
    carbs_g: float | None = None
    fat_g: float | None = None
    override: bool = False
    fiber_g: float | None = None
    alcohol_g: float | None = None
    estimated_total_calories: float | None = None
    confidence: Literal["low", "medium", "high"] = "medium"

    def nutrition(self):
        return self.model_dump(exclude={"ingredients", "override"})


def brew() -> Meal:
    """Tea or coffee, counting only the milk. Generic estimate, no verified label."""
    milk = Portion(
        name="Semi-skimmed milk",
        quantity=89,
        unit="ml",
        estimate=EstimateBasis(
            quantity=100,
            unit="ml",
            nutrition=Nutrients(
                protein_g=3.6, carbs_g=4.8, fat_g=1.7, estimated_total_calories=49
            ),
        ),
    )
    return Meal(meal_label="Brew", ingredients=[milk])


class Command(Input):
    event_id: UUID
    scope: str = Field(pattern=r"^[a-f0-9]{64}$")


class Product(Command):
    action: Literal["product"]
    product_id: ProductId | None = None
    revision: int = Field(ge=0, le=2147483646)
    checked: bool
    label: ProductLabel


class Preview(Input):
    scope: str = Field(pattern=r"^[a-f0-9]{64}$")
    ingredients: list[Portion] = Field(min_length=1, max_length=40)


class Save(Command):
    action: Literal["save"]
    slot: Slot
    version: int = Field(ge=0)
    meal: Meal


class Log(Command):
    action: Literal["log"]
    slot: Slot
    version: int = Field(gt=0)


class Add(Command):
    action: Literal["add"]
    meal: Meal


class Amend(Command):
    action: Literal["amend"]
    log_id: int = Field(gt=0, lt=2**63)
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    meal: Meal


class MealTarget(Command):
    log_id: int = Field(gt=0, lt=2**63)
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")


class DeleteMeal(MealTarget):
    action: Literal["delete"]
    confirmation: Literal["DELETE MEAL"]


class RestoreMeal(MealTarget):
    action: Literal["restore"]


class PhotoPortion(Command):
    """Absolute share of the photographed meal, never of the last correction."""

    action: Literal["photo_portion"]
    log_id: int = Field(gt=0, lt=2**63)
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    percent: Literal[50, 75, 100, 150, 200]


class Check(Command):
    action: Literal["check"]


COMMAND = TypeAdapter(
    Annotated[
        Save
        | Log
        | Add
        | Amend
        | PhotoPortion
        | Check
        | Product
        | DeleteMeal
        | RestoreMeal,
        Field(discriminator="action"),
    ]
)


def _diary_portions(snapshot):
    """Recover editable gram bases from original, unamended native estimates.

    Older manual totals and estimates without exact row correspondence stay
    manual. Reading a diary never changes a stored receipt or meal total.
    """
    portions = snapshot.get("ingredients", [])
    breakdown = snapshot.get("breakdown", [])
    items = snapshot.get("estimate", {}).get("ingredients", [])
    if breakdown or not items or len(items) != len(portions):
        return portions, breakdown
    derived = []
    try:
        for portion, item in zip(portions, items):
            if (portion["name"], portion["quantity"], portion["unit"]) != (
                item["name"][:100].strip(),
                item["grams"],
                "g",
            ):
                return portions, breakdown
            macros = {
                k: Decimal(str(item[k])) for k in ("protein_g", "carbs_g", "fat_g")
            }
            kcal = estimate_calories(**macros, alcohol_g=None)
            basis = dict(
                quantity=item["grams"],
                unit="g",
                nutrition={
                    **{k: float(v) for k, v in macros.items()},
                    "estimated_total_calories": float(kcal),
                },
            )
            derived.append(Portion.model_validate({**portion, "estimate": basis}))
    except (ValidationError, KeyError):
        return portions, breakdown
    result = calculate_portions(derived, {})
    return [p.model_dump() for p in derived], result["breakdown"]


def _photo_percent(snapshot):
    if snapshot.get("estimate", {}).get("source") == "photo_estimate":
        return 100
    if snapshot.get("photo_origin"):
        return snapshot["photo_percent"]
    return None


def _photo_meal(session, command: PhotoPortion):
    # Only a native receipt for this exact profile, log and revision can
    # supply the baseline. A normal editor or external amendment breaks the chain.
    history = session.snapshots([command.log_id])
    current = history.get((command.log_id, command.revision), {})
    origin = current.get("photo_origin", command.revision)
    original = history.get((command.log_id, origin), {})
    if (
        not _photo_percent(current)
        or original.get("estimate", {}).get("source") != "photo_estimate"
    ):
        raise ConflictError("This photo estimate has changed. Review the diary.")
    meal = Meal.model_validate(
        {k: v for k, v in original.items() if k in Meal.model_fields}
    )
    if command.percent != 100:
        items, breakdown = _diary_portions(original)
        if not breakdown:
            raise BadRequestError("Use Edit to adjust this meal.")
        portions = [
            Portion.model_validate(
                {
                    **item,
                    "quantity": float(
                        Decimal(str(item["quantity"])) * command.percent / 100
                    ),
                }
            )
            for item in items
        ]
        meal = meal.model_copy(update={"ingredients": portions})
    metadata = dict(photo_origin=origin, photo_percent=command.percent)
    if command.percent == 100:
        # Restore the exact original totals and editable per-ingredient bases.
        metadata["estimate"] = original["estimate"]
    return meal, metadata


class FoodService:
    def __init__(self, repository, profile: UserProfile, user_id: int):
        if not profile.id or not profile.is_active:
            raise NotFoundError("An active profile is required.")
        self.repository = repository
        self.user_id = user_id
        self.profile_id = profile.id
        self.profile_name = profile.display_name
        self.zone = ZoneInfo(profile.timezone)
        # Concurrency guard for a tab left open during an account/profile change.
        self.scope = sha256(
            f"food:{user_id}:{profile.id}:{profile.timezone}".encode()
        ).hexdigest()

    def day(self, selected: date | None = None):
        today = datetime.now(self.zone).date()
        day = (selected or today).isoformat()
        with self.repository.session(self.profile_id) as session:
            nutrition = NutritionService(session.dal)
            summary = nutrition.daily_summary_for_profile(self.profile_id, day)
            entries = nutrition.daily_logs_for_profile(self.profile_id, day, limit=100)
            deleted = session.deleted(day)
            for item in deleted:
                item["time"] = (
                    item.pop("eaten_at").astimezone(self.zone).strftime("%H:%M")
                )
            snapshots = session.snapshots([entry["id"] for entry in entries])
            for entry in entries:
                snapshot = snapshots.get((entry["id"], entry["revision"]), {})
                entry["ingredients"], entry["breakdown"] = _diary_portions(snapshot)
                entry["photo_percent"] = _photo_percent(snapshot)
                entry["override"] = snapshot.get("override", False)

                entry["time"] = (
                    datetime.fromisoformat(entry["eaten_at"])
                    .astimezone(self.zone)
                    .strftime("%H:%M")
                )
            return dict(
                scope=self.scope,
                profile_name=self.profile_name,
                today=today.isoformat(),
                date=day,
                saved=session.saved(today),
                summary=summary,
                entries=entries,
                deleted=deleted,
            )

    def catalogue(self):
        with self.repository.session(self.profile_id) as session:
            return {"scope": self.scope, "products": session.catalogue()}

    def _save_product(self, session, command, digest, today):
        label = command.label
        if label.checked_on > today:
            raise BadRequestError("The label check date cannot be in the future.")
        if not command.checked:
            raise BadRequestError("Check the nutrition against the stated source.")
        product_id = command.product_id or str(command.event_id)
        current = {p["product_id"]: p for p in session.catalogue()}
        prior = current.get(product_id)
        if command.product_id and not prior:
            raise NotFoundError("Product not found.")
        if command.revision != (prior["revision"] if prior else 0) or bool(
            prior
        ) != bool(command.product_id):
            raise ConflictError("This label has changed. Reopen the catalogue.")
        for key, other in current.items():
            if key == product_id:
                continue
            existing = other["label"]
            if (
                label.gtin
                and existing["barcode"]
                and existing["barcode"].zfill(14) == label.gtin
            ):
                raise ConflictError("This barcode is already in your catalogue.")
            if (
                not label.barcode
                and not existing["barcode"]
                and (
                    label.brand.casefold(),
                    label.name.casefold(),
                    label.pack_size,
                    label.pack_unit,
                )
                == (
                    existing["brand"].casefold(),
                    existing["name"].casefold(),
                    existing["pack_size"],
                    existing["pack_unit"],
                )
            ):
                raise ConflictError("This pack is already in your catalogue.")
        session.insert_label(
            product_id=product_id,
            revision=command.revision + 1,
            event_id=command.event_id,
            digest=digest,
            label=label,
            user_id=self.user_id,
        )

    def preview(self, request: Preview):
        if self.scope != request.scope:
            raise ConflictError("Your active profile changed. Reload Food.")
        with self.repository.session(self.profile_id) as session:
            return self._calculate(session, request.ingredients)

    @staticmethod
    def _calculate(session, ingredients):
        keys = {
            (item.product.product_id, item.product.revision)
            for item in ingredients
            if item.product
        }
        labels = {
            key: ProductLabel.model_validate_json(json.dumps(label))
            for key, label in session.labels(keys).items()
        }
        try:
            return calculate_portions(ingredients, labels)
        except NutritionValidationError as exc:
            raise BadRequestError(str(exc)) from exc

    def analysis_id(self, event_id: UUID) -> UUID:
        # A server-derived key for PostgreSQL admission. Only the winning
        # reservation reaches the external provider, even across workers.
        return uuid5(NAMESPACE_URL, f"pete:food:{self.profile_id}:{event_id}")

    def execute(
        self,
        command: Save
        | Log
        | Add
        | Amend
        | PhotoPortion
        | Check
        | Product
        | DeleteMeal
        | RestoreMeal,
        *,
        now=None,
    ):
        if self.scope != command.scope:
            raise ConflictError("Your active profile changed. Reload Food.")
        exclude = None
        # Keep hashes of pre-catalogue commands replayable after upgrade.
        if (
            isinstance(command, (Save, Add, Amend))
            and not command.meal.override
            and not any(p.product or p.estimate for p in command.meal.ingredients)
        ):
            exclude = {
                "meal": {
                    "override": True,
                    "ingredients": {"__all__": {"product", "estimate"}},
                }
            }
        digest = sha256(command.model_dump_json(exclude=exclude).encode()).hexdigest()
        return self._persist(command, digest, now=now)

    def _persist(self, command, digest, *, now=None, estimate=None):
        with self.repository.session(self.profile_id, write=True) as session:
            receipt = session.receipt(command.event_id)
            if receipt:
                if not isinstance(command, Check) and receipt["request_hash"] != digest:
                    raise ConflictError(
                        "This request ID was used for a different meal."
                    )
            else:
                analysis = session.analysis(self.analysis_id(command.event_id))
                if estimate is not None:
                    if (
                        not analysis
                        or not analysis["current"]
                        or analysis["outcome"] != "success"
                    ):
                        raise ConflictError(
                            "Expired or unverified estimate. No meal logged."
                        )
                    now = analysis["started_at"]
                elif (
                    analysis
                    and analysis["current"]
                    and analysis["outcome"] in ("pending", "success")
                ):
                    raise DataAccessError("Still checking this meal.")
                elif isinstance(command, Check):
                    raise NotFoundError("No matching receipt.")
                elif analysis:
                    raise ConflictError("This request ID is reserved.")
                self._apply(
                    session,
                    command,
                    digest,
                    now or datetime.now(timezone.utc),
                    estimate,
                )
                receipt = session.receipt(command.event_id)
                if not receipt or receipt["request_hash"] != digest:
                    raise DataAccessError("Could not verify the receipt.")
            receipt.pop("request_hash")
        # Return only after PostgreSQL has committed the receipt and, if applicable, the entry.
        return receipt

    def _apply(self, session, command, digest, now, estimate):
        today = now.astimezone(self.zone).date()
        if isinstance(command, (DeleteMeal, RestoreMeal)):
            return session.change_visibility(command, digest, self.user_id)
        if isinstance(command, Product):
            return self._save_product(session, command, digest, today)
        photo = None
        if isinstance(command, PhotoPortion):
            meal, photo = _photo_meal(session, command)
            # Reuse normal ownership, optimistic concurrency, amendment and receipt checks.
            command = Amend(
                action="amend",
                meal=meal,
                **command.model_dump(exclude={"action", "percent"}),
            )
        slot = version = previous = None
        entry = {}
        if isinstance(command, (Save, Log)):
            slot = command.slot
            saved = session.saved(today).get(slot)
            version = saved["version"] if saved else 0
            if version != command.version:
                raise ConflictError(
                    "This saved meal changed. Reload Food before logging."
                )
        if isinstance(command, Log):
            if saved["logged"]:
                raise ConflictError("Already logged today. Review today's entries.")
            meal = Meal.model_validate(
                {k: v for k, v in saved["meal"].items() if k in Meal.model_fields}
            )
        else:
            meal = command.meal
        calculation = None
        source = "saved_meal" if slot else "manual"
        if any(p.product or p.estimate for p in meal.ingredients):
            calculation = self._calculate(session, meal.ingredients)
            portions = [
                p.model_copy(update={"name": row["name"]})
                for p, row in zip(meal.ingredients, calculation["breakdown"])
            ]
            changes = {"ingredients": portions}
            if not meal.override:
                changes.update(calculation["totals"])
                source = (
                    "product_label"
                    if all(p.product for p in portions)
                    else "ingredient_estimate"
                )
            else:
                source = "manual_override"
            meal = meal.model_copy(update=changes)
        try:
            record = build_nutrition_log_record(
                meal.nutrition(), timezone_name=str(self.zone), now=now
            )
        except NutritionValidationError as exc:
            raise BadRequestError(str(exc)) from exc
        snapshot = meal.model_dump()
        snapshot["calories_est"] = float(record.calories_est)
        if calculation:
            snapshot.update(calculation)
        if photo:
            snapshot.update(photo)
            source = "photo_estimate"
        if estimate:
            snapshot["estimate"] = estimate
        nutrition = NutritionService(session.dal, timezone_name=str(self.zone))
        if isinstance(command, Save):
            if not meal.ingredients:
                raise BadRequestError("Include at least one ingredient.")
            version += 1
        else:
            if isinstance(command, Amend):
                previous = nutrition.get_log_for_profile(
                    self.profile_id, log_id=command.log_id, client_event_id=None
                )
                if previous["revision"] != command.revision:
                    raise ConflictError(
                        "This entry changed. Review the latest version."
                    )
                patch = meal.nutrition()
                if calculation or previous["source"] in (
                    "product_label",
                    "ingredient_estimate",
                    "manual_override",
                ):
                    patch["source"] = source
                entry = nutrition.update_log_for_profile(
                    self.profile_id,
                    command.log_id,
                    patch,
                    expected_revision=command.revision,
                    now=now,
                )
                locator = dict(log_id=command.log_id, client_event_id=None)
            else:
                client_id = f"food-{command.event_id}"
                payload = dict(
                    **meal.nutrition(),
                    client_event_id=client_id,
                    context=slot,
                    source=estimate["source"] if estimate else source,
                    notes=estimate["assumptions"][:500] if estimate else None,
                )
                entry = nutrition.log_macros_for_profile(
                    self.profile_id, payload, now=now, strict_replay=True
                )
                locator = dict(log_id=None, client_event_id=client_id)
            verified = nutrition.get_log_for_profile(self.profile_id, **locator)
            if (
                verified["id"] != entry["id"]
                or verified["revision"] != entry["revision"]
            ):
                raise DataAccessError("Could not verify the nutrition entry.")
        session.record(
            event_id=command.event_id,
            action=command.action,
            digest=digest,
            slot=slot,
            version=version,
            meal=snapshot,
            entry=entry,
            previous=previous,
        )
