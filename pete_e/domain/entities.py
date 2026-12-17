"""Domain entities representing training plans and workouts."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Iterable, Mapping, MutableMapping, Sequence

from pete_e.domain.configuration import get_settings
from pete_e.utils import math as math_utils


def _metric_values(metrics: Sequence[Mapping[str, object]], key: str) -> list[float]:
    values: list[float] = []
    for metric in metrics:
        value = metric.get(key)
        if value is None:
            continue
        try:
            values.append(float(value))
        except (TypeError, ValueError):
            continue
    return values
    """Perform metric values."""


@dataclass
class Exercise:
    """Legacy repetition prescription with an installation-scoped catalog ID.

    Canonical UUID performance rules/targets live in exercise_performance.py.
    W04 owns adopting those values in plans; names and rep counts here cannot
    establish historical duration or side evidence.
    """

    id: int | None
    name: str
    sets: int | None = None
    reps: int | None = None
    rir: float | None = None
    weight_target: float | None = None
    muscle_group: str | None = None

@dataclass
class Workout:
    """A scheduled workout within a training week."""

    id: int | None
    day_of_week: int
    slot: str | None = None
    is_cardio: bool = False
    type: str = "weights"
    percent_1rm: float | None = None
    exercise: Exercise | None = None
    intensity: str | None = None
    comment: str | None = None
    optional: bool = False
    recovery_focused: bool = False
    details: MutableMapping[str, object] | None = None
    programmed_difficulty: int | None = None

    def is_weights_session(self) -> bool:
        return not self.is_cardio and self.type == "weights"
        """Perform is weights session."""

    @property
    def weight_target(self) -> float | None:
        return self.exercise.weight_target if self.exercise else None
        """Perform weight target."""


@dataclass
class Week:
    """A training week containing multiple workouts."""

    week_number: int
    start_date: date | None = None
    is_test: bool = False
    workouts: list[Workout] = field(default_factory=list)

    def weights_workouts(self) -> Iterable[Workout]:
        for workout in self.workouts:
            if workout.is_weights_session():
                yield workout
        """Perform weights workouts."""

@dataclass
class Plan:
    """Structured training plan consisting of multiple weeks."""

    start_date: date | None = None
    weeks: list[Week] = field(default_factory=list)
    metadata: MutableMapping[str, object] | None = None

    def muscle_totals(
        self,
        *,
        required_groups: Iterable[str],
    ) -> Mapping[str, float]:
        totals: dict[str, float] = {}
        for week in self.weeks:
            for workout in week.workouts:
                if workout.exercise is None:
                    continue
                muscle_group = workout.exercise.muscle_group
                if muscle_group is None:
                    continue
                sets = workout.exercise.sets
                if sets is None:
                    continue
                totals[muscle_group] = totals.get(muscle_group, 0.0) + float(sets)

        for group in required_groups:
            totals.setdefault(group, 0.0)
        return totals
        """Perform muscle totals."""


def compute_recovery_flag(
    metrics_7d: Sequence[Mapping[str, object]],
    metrics_baseline: Sequence[Mapping[str, object]],
) -> bool:
    """Return True when recovery markers are within the expected range."""

    rhr_7 = math_utils.mean_or_none(_metric_values(metrics_7d, "hr_resting"))
    sleep_7 = math_utils.mean_or_none(
        _metric_values(metrics_7d, "sleep_asleep_minutes")
    )
    rhr_baseline = math_utils.mean_or_none(
        _metric_values(metrics_baseline, "hr_resting")
    )
    sleep_baseline = math_utils.mean_or_none(
        _metric_values(metrics_baseline, "sleep_asleep_minutes")
    )

    if (
        rhr_baseline is None
        or rhr_7 is None
        or sleep_baseline is None
        or sleep_7 is None
    ):
        return True

    domain_settings = get_settings()
    rhr_limit = rhr_baseline * (1 + domain_settings.rhr_allowed_increase)
    sleep_limit = sleep_baseline * domain_settings.sleep_allowed_decrease
    if rhr_7 > rhr_limit or sleep_7 < sleep_limit:
        return False
    return True
