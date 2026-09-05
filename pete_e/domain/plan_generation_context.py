"""Immutable inputs supplied to the legacy plan-generation workflow."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping, cast

from pete_e.domain.running_planner import RunningGoal


class PlanGenerationSource(str, Enum):
    """Coarse source categories used by the Stage 1 context seam."""

    REQUEST_ARGUMENT = "request_argument"
    PERSISTED_PROFILE = "persisted_profile"
    PERSISTED_RUNNING_GOAL = "persisted_running_goal"
    LEGACY_SETTINGS = "legacy_settings"
    PERSISTED_TRAINING_MAXES = "persisted_training_maxes"
    PERSISTED_PROFILE_TRAINING_MAX = "persisted_profile_training_max"
    LEGACY_TRAINING_MAX_FALLBACK = "legacy_training_max_fallback"
    PERSISTED_PROVIDER_OBSERVATIONS = "persisted_provider_observations"
    PROFILE_SCOPED_HEALTH_OBSERVATIONS = "profile_scoped_health_observations"
    PROFILE_SCOPED_STRUCTURED_RUNNING_OBSERVATIONS = (
        "profile_scoped_structured_running_observations"
    )
    MISSING_UNAVAILABLE = "missing_unavailable"


@dataclass(frozen=True, slots=True)
class AthleteReference:
    """Stable profile identity without importing display identity into planning."""

    profile_id: int | None
    profile_slug: str


@dataclass(frozen=True, slots=True)
class PlanGenerationInputProvenance:
    """Lightweight origin and availability information for one context input."""

    source: PlanGenerationSource
    available: bool
    detail: str
    record_count: int | None = None


@dataclass(frozen=True, slots=True)
class PlanGenerationContextProvenance:
    """Fixed provenance fields for the inputs currently used by generation."""

    athlete_ref: PlanGenerationInputProvenance
    generation_date: PlanGenerationInputProvenance
    running_goal: PlanGenerationInputProvenance
    training_maxes: PlanGenerationInputProvenance
    recent_health_observations: PlanGenerationInputProvenance
    recent_running_observations: PlanGenerationInputProvenance
    training_max_lift_sources: Mapping[str, PlanGenerationSource] = field(
        default_factory=dict
    )

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "training_max_lift_sources",
            _freeze(self.training_max_lift_sources),
        )


def _freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    if isinstance(value, (set, frozenset)):
        return frozenset(_freeze(item) for item in value)
    return value


def _thaw(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _thaw(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_thaw(item) for item in value]
    if isinstance(value, frozenset):
        return {_thaw(item) for item in value}
    return value


@dataclass(frozen=True, slots=True)
class PlanGenerationContext:
    """Point-in-time, read-only snapshot of current plan-generation inputs.

    This is a transitional boundary around the values consumed by the existing
    planners. It deliberately does not model capability, programme lifecycle,
    readiness decisions, prescriptions, or the future athlete state model.
    """

    athlete_ref: AthleteReference
    generation_date: date
    running_goal: RunningGoal
    training_maxes: Mapping[str, float | None]
    recent_health_observations: tuple[Mapping[str, Any], ...]
    recent_running_observations: tuple[Mapping[str, Any], ...]
    provenance: PlanGenerationContextProvenance

    def __post_init__(self) -> None:
        object.__setattr__(self, "training_maxes", _freeze(self.training_maxes))
        object.__setattr__(
            self,
            "recent_health_observations",
            tuple(_freeze(item) for item in self.recent_health_observations),
        )
        object.__setattr__(
            self,
            "recent_running_observations",
            tuple(_freeze(item) for item in self.recent_running_observations),
        )

    def copy_training_maxes(self) -> dict[str, float | None]:
        """Return the mutable dictionary expected by the legacy PlanFactory."""

        return cast(dict[str, float | None], _thaw(self.training_maxes))

    def copy_health_observations(self) -> list[dict[str, Any]]:
        """Return mutable rows for the existing running planner interface."""

        return [_thaw(item) for item in self.recent_health_observations]

    def copy_running_observations(self) -> list[dict[str, Any]]:
        """Return mutable rows for the existing running planner interface."""

        return [_thaw(item) for item in self.recent_running_observations]


__all__ = [
    "AthleteReference",
    "PlanGenerationContext",
    "PlanGenerationContextProvenance",
    "PlanGenerationInputProvenance",
    "PlanGenerationSource",
]
