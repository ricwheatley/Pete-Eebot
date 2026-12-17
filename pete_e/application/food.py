"""Native food commands. Authority and local dates come from the browser session."""

from __future__ import annotations

from datetime import date, datetime, timezone
from hashlib import sha256
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from pete_e.application.exceptions import (
    BadRequestError,
    ConflictError,
    DataAccessError,
    NotFoundError,
)
from pete_e.application.nutrition_service import NutritionService
from pete_e.domain.nutrition import build_nutrition_log_record, NutritionValidationError
from pete_e.domain.profile import UserProfile

Slot = Literal["breakfast", "lunch"]


class Input(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        str_strip_whitespace=True,
        allow_inf_nan=False,
        hide_input_in_errors=True,
    )


class Portion(Input):
    name: str = Field(min_length=1, max_length=100)
    quantity: float = Field(gt=0, le=100000)
    unit: str = Field(min_length=1, max_length=24)


class Meal(Input):
    meal_label: str = Field(min_length=1, max_length=80)
    ingredients: list[Portion] = Field(max_length=40)
    protein_g: float
    carbs_g: float
    fat_g: float
    fiber_g: float | None = None
    alcohol_g: float | None = None
    estimated_total_calories: float | None = None
    confidence: Literal["low", "medium", "high"] = "medium"

    def nutrition(self):
        return self.model_dump(exclude={"ingredients"})


class Command(Input):
    event_id: UUID
    scope: str = Field(pattern=r"^[a-f0-9]{64}$")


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


class Check(Command):
    action: Literal["check"]


COMMAND = TypeAdapter(
    Annotated[Save | Log | Add | Amend | Check, Field(discriminator="action")]
)


class FoodService:
    def __init__(self, repository, profile: UserProfile, user_id: int):
        if not profile.id or not profile.is_active:
            raise NotFoundError("An active profile is required.")
        self.repository = repository
        self.profile_id = profile.id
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
            portions = session.portions([entry["id"] for entry in entries])
            for entry in entries:
                entry["ingredients"] = portions.get(
                    (entry["id"], entry["revision"]), []
                )
                entry["time"] = (
                    datetime.fromisoformat(entry["eaten_at"])
                    .astimezone(self.zone)
                    .strftime("%H:%M")
                )
            return dict(
                scope=self.scope,
                today=today.isoformat(),
                date=day,
                saved=session.saved(today),
                summary=summary,
                entries=entries,
            )

    def execute(self, command: Save | Log | Add | Amend | Check, *, now=None):
        if self.scope != command.scope:
            raise ConflictError("Your active profile changed. Reload Food.")
        digest = sha256(command.model_dump_json().encode()).hexdigest()
        with self.repository.session(self.profile_id, write=True) as session:
            receipt = session.receipt(command.event_id)
            if receipt:
                if not isinstance(command, Check) and receipt["request_hash"] != digest:
                    raise ConflictError(
                        "This request ID was used for a different meal."
                    )
            elif isinstance(command, Check):
                raise NotFoundError("No matching receipt.")
            else:
                self._apply(session, command, digest, now or datetime.now(timezone.utc))
                receipt = session.receipt(command.event_id)
                if not receipt or receipt["request_hash"] != digest:
                    raise DataAccessError("Could not verify the receipt.")
            receipt.pop("request_hash")
        # Return only after PostgreSQL has committed the receipt and, if applicable, the entry.
        return receipt

    def _apply(self, session, command, digest, now):
        today = now.astimezone(self.zone).date()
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
                {k: v for k, v in saved["meal"].items() if k != "calories_est"}
            )
        else:
            meal = command.meal
        try:
            record = build_nutrition_log_record(
                meal.nutrition(), timezone_name=str(self.zone), now=now
            )
        except NutritionValidationError as exc:
            raise BadRequestError(str(exc)) from exc
        snapshot = meal.model_dump()
        snapshot["calories_est"] = float(record.calories_est)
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
                entry = nutrition.update_log_for_profile(
                    self.profile_id,
                    command.log_id,
                    meal.nutrition(),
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
                    source="saved_meal" if slot else "manual",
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
