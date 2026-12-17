"""Source identity and availability shared by coaching reads and historic snapshots."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum
from typing import Any


class EvidenceSource(str, Enum):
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
    """Stable profile identity without a display name."""

    profile_id: int | None
    profile_slug: str


@dataclass(frozen=True, slots=True)
class InputProvenance:
    """Lightweight origin and availability information for one context input."""

    source: EvidenceSource
    available: bool
    detail: str
    record_count: int | None = None
    supported: bool = True
    latest_day: date | None = None
    revision_verified: bool = False

    def describe(self, cutoff: date) -> dict[str, Any]:
        age = (cutoff - self.latest_day).days if self.latest_day else None
        compatibility = self.source in {
            EvidenceSource.LEGACY_SETTINGS,
            EvidenceSource.PERSISTED_TRAINING_MAXES,
        }
        if (
            self.source is EvidenceSource.PERSISTED_PROFILE_TRAINING_MAX
            and not self.revision_verified
        ):
            compatibility = True
        status = "available" if self.available else "unavailable"
        if not self.supported:
            status = "unsupported"
        elif not self.available and self.source in {
            EvidenceSource.PROFILE_SCOPED_HEALTH_OBSERVATIONS,
            EvidenceSource.PROFILE_SCOPED_STRUCTURED_RUNNING_OBSERVATIONS,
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
