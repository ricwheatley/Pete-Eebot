"""Versioned coaching evidence and the compatibility projection for PlanFactory."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from enum import Enum
from hashlib import sha256
from types import MappingProxyType
from typing import Any, Literal, Mapping, cast
from uuid import UUID
from zoneinfo import ZoneInfo

from pete_e.domain.prescription_validation import (
    PrescriptionValidationError,
    validate_training_maxes,
)
from pete_e.domain.running_planner import RunningGoal
from pete_e.domain.workout_evidence import HistoryWindow, ObservedHistory

HISTORY_DAYS = 180
LOAD_DAYS = 14
SNAPSHOT_VERSION = 2
Selection = Literal["command", "aggregate", "default", "settings"]


def observation_end(generation_date: date, command_day: date | None) -> date:
    return min(generation_date, command_day or generation_date) - timedelta(days=1)


class PlanGenerationSource(str, Enum):
    """Stable input sources, including historical compatibility labels."""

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
    supported: bool = True
    latest_day: date | None = None
    revision_verified: bool = False

    def describe(self, cutoff: date) -> dict[str, Any]:
        age = (cutoff - self.latest_day).days if self.latest_day else None
        compatibility = self.source in {
            PlanGenerationSource.LEGACY_SETTINGS,
            PlanGenerationSource.PERSISTED_TRAINING_MAXES,
        }
        if (
            self.source is PlanGenerationSource.PERSISTED_PROFILE_TRAINING_MAX
            and not self.revision_verified
        ):
            compatibility = True
        status = "available" if self.available else "unavailable"
        if not self.supported:
            status = "unsupported"
        elif not self.available and self.source in {
            PlanGenerationSource.PROFILE_SCOPED_HEALTH_OBSERVATIONS,
            PlanGenerationSource.PROFILE_SCOPED_STRUCTURED_RUNNING_OBSERVATIONS,
        }:
            status = "empty"
        if age is not None:
            freshness = "recent" if age < 7 else "stale"
        elif not self.available:
            freshness = "unknown"
        elif self.revision_verified:
            freshness = "revision_verified"
        else:
            freshness = "not_dated"
        return {
            "source": self.source.value,
            "detail": self.detail,
            "record_count": self.record_count,
            "available": self.available,
            "status": status,
            "compatibility": compatibility,
            "supported": self.supported,
            "latest_day": self.latest_day.isoformat() if self.latest_day else None,
            "age_days": age,
            "freshness": freshness,
            "confidence": "none"
            if not self.available
            else "limited"
            if compatibility or freshness == "stale"
            else "direct",
        }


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

    training_max_assessments: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "training_max_assessments", _freeze(self.training_max_assessments)
        )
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


def _json_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_value(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return sorted((_json_value(item) for item in value), key=_canonical)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("Non-finite coaching observation")
        return {"decimal": str(value)}
    if isinstance(value, UUID):
        return str(value)
    return value


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


@dataclass(frozen=True, slots=True)
class StrengthWindow:
    """Leased external kg × repetitions over the final 14 complete days."""

    status: str = "unsupported"
    workload_kg: float | None = None
    connection_id: str | None = None
    group_count: int = 0


@dataclass(frozen=True, slots=True)
class PlanGenerationContext:
    """Immutable v1 or v2. Only the application assembler discovers evidence."""

    athlete_ref: AthleteReference
    generation_date: date
    running_goal: RunningGoal
    training_maxes: Mapping[str, float | None]
    recent_health_observations: tuple[Mapping[str, Any], ...]
    recent_running_observations: tuple[Mapping[str, Any], ...]
    provenance: PlanGenerationContextProvenance
    timezone_name: str
    selection: Selection
    command_day: date | None = None
    # Runtime correlation only. Neither a coaching input nor a permission.
    command_id: str | None = field(default=None, repr=False)
    strength: StrengthWindow = StrengthWindow()
    observed_history: ObservedHistory | None = None

    @property
    def observation_cutoff(self) -> date:
        return observation_end(self.generation_date, self.command_day)

    @property
    def window_start(self) -> date:
        return self.observation_cutoff - timedelta(days=HISTORY_DAYS - 1)

    @property
    def can_generate_loaded_plan(self) -> bool:
        try:
            validate_training_maxes(self.training_maxes)
        except PrescriptionValidationError:
            return False
        return True

    def _summary(self) -> dict[str, Any]:
        p = self.provenance
        cutoff = self.observation_cutoff
        return {
            "version": SNAPSHOT_VERSION if self.observed_history else 1,
            "athlete_ref": {
                **asdict(self.athlete_ref),
                "provenance": p.athlete_ref.describe(cutoff),
            },
            "selection": self.selection,
            "generation_date": self.generation_date.isoformat(),
            "command_day": self.command_day.isoformat() if self.command_day else None,
            "timezone": self.timezone_name,
            "window_start": self.window_start.isoformat(),
            "observation_cutoff": cutoff.isoformat(),
            "observation_scope": "owned_only"
            if self.athlete_ref.profile_id is not None
            else "null_only",
            "sources": {
                "running_goal": p.running_goal.describe(cutoff),
                "training_maxes": p.training_maxes.describe(cutoff),
                **(
                    {"completed_history": self.observed_history.describe()}
                    if self.observed_history
                    else {}
                ),
                "strength": {"status": self.strength.status, "days": LOAD_DAYS},
                "health": p.recent_health_observations.describe(cutoff),
                "running": p.recent_running_observations.describe(cutoff),
            },
            "lift_sources": {
                key: source.value for key, source in p.training_max_lift_sources.items()
            },
            "capabilities": {
                "loaded_plan": self.can_generate_loaded_plan,
                "coordinator_evidence": True,
            },
        }

    def serialize(self) -> str:
        """Canonical sensitive input document. Never persist this in plan metadata."""
        return _canonical(
            _json_value(
                {
                    **self._summary(),
                    "generation_date_source": self.provenance.generation_date.describe(
                        self.observation_cutoff
                    ),
                    "training_max_assessments": self.provenance.training_max_assessments,
                    "running_goal": asdict(self.running_goal),
                    "training_maxes": self.training_maxes,
                    "strength": asdict(self.strength),
                    **(
                        {"completed_history": asdict(self.observed_history)}
                        if self.observed_history
                        else {}
                    ),
                    "health": self.recent_health_observations,
                    "running": self.recent_running_observations,
                }
            )
        )

    @property
    def snapshot_id(self) -> str:
        return sha256(self.serialize().encode("utf-8")).hexdigest()

    def diagnostics(self) -> dict[str, Any]:
        return {**self._summary(), "snapshot_id": self.snapshot_id}

    def __post_init__(self) -> None:
        ZoneInfo(self.timezone_name)
        if self.selection not in {"command", "aggregate", "default", "settings"}:
            raise ValueError("Unknown profile selection")
        owner = self.athlete_ref.profile_id
        if self.observed_history and (
            owner is None
            or self.observed_history.window
            != HistoryWindow(
                owner,
                self.timezone_name,
                self.observation_cutoff - timedelta(days=LOAD_DAYS - 1),
                self.observation_cutoff,
            )
        ):
            raise ValueError("Workout history outside snapshot scope")
        if owner is not None:
            if type(owner) is not int or owner < 1:
                raise ValueError("Invalid snapshot profile")
            for lift in self.training_maxes:
                if (
                    self.provenance.training_max_lift_sources.get(lift)
                    is not PlanGenerationSource.PERSISTED_PROFILE_TRAINING_MAX
                ):
                    raise ValueError(
                        "Persisted snapshot requires owned training maxima"
                    )
        if (
            self.selection == "command"
            and self.provenance.running_goal.source
            is PlanGenerationSource.LEGACY_SETTINGS
        ):
            raise ValueError("Command snapshot cannot use a settings goal")
        if (self.selection == "command") != bool(self.command_id):
            raise ValueError("Command selection requires its execution identity")
        if (self.selection == "command") != (self.command_day is not None):
            raise ValueError("Command selection requires its retained calendar")
        if (self.selection == "settings") != (self.athlete_ref.profile_id is None):
            raise ValueError("Snapshot selection and profile disagree")
        for row in (
            *self.recent_health_observations,
            *self.recent_running_observations,
        ):
            day = row.get("workout_date", row.get("date"))
            if (
                type(day) is not date
                or not self.window_start <= day <= self.observation_cutoff
            ):
                raise ValueError("Observation outside snapshot window")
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
    "HISTORY_DAYS",
    "LOAD_DAYS",
    "StrengthWindow",
    "SNAPSHOT_VERSION",
    "Selection",
    "observation_end",
    "AthleteReference",
    "PlanGenerationContext",
    "PlanGenerationContextProvenance",
    "PlanGenerationInputProvenance",
    "PlanGenerationSource",
]
