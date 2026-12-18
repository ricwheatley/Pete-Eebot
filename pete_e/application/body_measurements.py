"""Profile-local manual measurements. No provider writes or model calls."""

from datetime import date, datetime
from hashlib import sha256
from typing import Annotated, Literal, Protocol
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field

from pete_e.application.exceptions import BadRequestError, ConflictError, ForbiddenError
from pete_e.domain.profile import UserProfile
from pete_e.domain.user_helpers import calculate_age

TAPE = {
    "chest": "Chest",
    "waist": "Waist",
    "hips": "Hips",
    "neck": "Neck",
    "left_thigh": "Left thigh",
    "right_thigh": "Right thigh",
    "left_arm": "Left upper arm",
    "right_arm": "Right upper arm",
    "left_calf": "Left calf",
    "right_calf": "Right calf",
    "left_forearm": "Left forearm",
    "right_forearm": "Right forearm",
    "shoulders": "Shoulders",
}
SITES = {
    "men": ("chest", "abdomen", "thigh"),
    "women": ("triceps", "suprailiac", "thigh"),
}
STUDY_MAX_AGE = {"men": 61, "women": 55}
Equation = Literal["men", "women"]


class Reading(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, allow_inf_nan=False, hide_input_in_errors=True
    )
    scope: str = Field(pattern=r"^[a-f0-9]{64}$")
    event_id: UUID
    day: date
    revision: int = Field(ge=0, lt=2147483647)
    tape_cm: dict[str, Annotated[float, Field(gt=0, le=300, multiple_of=0.1)]]
    skinfolds_mm: dict[str, Annotated[float, Field(gt=0, le=100, multiple_of=0.1)]]
    equation: Equation | None = None
    age_years: int | None = Field(default=None, ge=18, le=120)


def age_on(birth: date | None, day: date) -> int | None:
    return calculate_age(birth, day) if birth else None


def body_fat(equation: Equation, folds: dict[str, float], age: int) -> float:
    """Jackson & Pollock (1978), Jackson, Pollock & Ward (1980), then Siri (1961)."""
    if folds.keys() != set(SITES[equation]):
        raise BadRequestError("Enter all three skinfolds for the selected equation.")
    if not 18 <= age <= 120:
        raise BadRequestError(
            "The three-site equations are for adults. Check the age on this date."
        )
    total = sum(folds.values())
    if equation == "men":
        density = 1.10938 - 0.0008267 * total + 0.0000016 * total**2 - 0.0002574 * age
    else:
        density = 1.0994921 - 0.0009929 * total + 0.0000023 * total**2 - 0.0001392 * age
    result = round(495 / density - 450, 1)
    # Beyond the turning point, larger skinfolds would predict less body fat.
    if (
        total >= (0.0008267 / 0.0000032 if equation == "men" else 0.0009929 / 0.0000046)
        or not 0 < result < 100
    ):
        raise BadRequestError(
            "Check the three skinfolds in millimetres. These values are outside the equation’s range."
        )
    return result


class Repository(Protocol):
    def history(self, profile_id: int, day: date) -> tuple[list[dict], str | None]: ...
    def append(
        self,
        profile_id: int,
        user_id: int,
        reading: Reading,
        age: int | None,
        result: float | None,
    ) -> int: ...


class Measurements:
    def __init__(self, repository: Repository, profile: UserProfile, user_id: int):
        if profile.id is None or not profile.is_active:
            raise ForbiddenError()
        self.profile_id = profile.id
        self.profile = profile
        self.repository = repository
        self.user_id = user_id
        self.scope = sha256(
            f"measurements:{user_id}:{profile.id}:{profile.timezone}".encode()
        ).hexdigest()
        self.today = datetime.now(ZoneInfo(profile.timezone)).date()

    def _check_date(self, day: date) -> None:
        if day > self.today or (
            self.profile.date_of_birth and day < self.profile.date_of_birth
        ):
            raise BadRequestError("Choose a measurement date from birth to today.")

    def view(self, selected: date | None) -> dict:
        day = selected or self.today
        self._check_date(day)
        history, previous = self.repository.history(self.profile_id, day)
        current = history[0] if history and history[0]["local_date"] == day else {}
        return dict(
            scope=self.scope,
            day=day,
            today=self.today,
            profile_name=self.profile.display_name,
            age=age_on(self.profile.date_of_birth, day),
            current=current,
            equation=current.get("equation") or previous,
            history=history,
            tape=TAPE,
            sites=SITES,
            study_max=STUDY_MAX_AGE,
        )

    def save(self, reading: Reading) -> int:
        if reading.scope != self.scope:
            raise ConflictError("Profile changed. Reload before saving.")
        self._check_date(reading.day)
        if reading.tape_cm.keys() - TAPE.keys():
            raise BadRequestError("Check the tape measurement names.")
        age = result = None
        if reading.skinfolds_mm:
            age = age_on(self.profile.date_of_birth, reading.day)
            if age is None:
                age = reading.age_years
            elif reading.age_years is not None and reading.age_years != age:
                raise BadRequestError(
                    "Age differs from the profile. Reload the measurement date."
                )
            if not reading.equation or age is None:
                raise BadRequestError(
                    "Choose an equation and enter age on the measurement date."
                )
            result = body_fat(reading.equation, reading.skinfolds_mm, age)
        elif reading.equation or reading.age_years is not None or not reading.tape_cm:
            raise BadRequestError(
                "Enter a tape measurement or a complete set of skinfolds."
            )
        return self.repository.append(
            self.profile_id, self.user_id, reading, age, result
        )
