"""Read-only assembly boundary for current plan-generation inputs."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from math import isfinite
from typing import Any, Callable, Mapping, Protocol

from pete_e.domain.workout_switch import switch_for
from pete_e.application.profile_health import ProfileHealthReader
from pete_e.application.profile_workouts import ProfileWorkoutReader
from pete_e.application.profile_running import ProfileRunningReader
from pete_e.application.running_goal import RunningGoalResolver
from pete_e.domain.plan_generation_context import (
    HISTORY_DAYS,
    LOAD_DAYS,
    Selection,
    StrengthWindow,
    observation_end,
    AthleteReference,
    PlanGenerationContext,
    PlanGenerationContextProvenance,
    PlanGenerationInputProvenance,
    PlanGenerationSource,
)
from pete_e.domain.command_target import current_target
from pete_e.domain.profile import UserProfile, profile_from_settings


class PlanGenerationContextAssembler(Protocol):
    """Application port for creating one immutable generation snapshot."""

    def assemble(self, *, generation_date: date) -> PlanGenerationContext: ...

    def assemble_for_profile(
        self,
        *,
        generation_date: date,
        profile_id: int,
    ) -> PlanGenerationContext: ...


class PlanGenerationDataSource(Protocol):
    """Minimum required read surface; observation reads remain legacy-optional."""

    def get_latest_training_maxes(self) -> Mapping[str, float | None]: ...


class DefaultProfileSource(Protocol):
    """Read-only source for default and aggregate-owned athlete profiles."""

    def get_default_profile(self) -> UserProfile | None: ...

    def get_profile_by_id(self, profile_id: int) -> UserProfile | None: ...


class LegacyPlanGenerationContextAssembler:
    """Single snapshot assembler, retaining the original public adapter name."""

    def __init__(
        self,
        *,
        data_source: PlanGenerationDataSource,
        settings_source: Any,
        profile_source: DefaultProfileSource | None = None,
        running_goal_resolver: RunningGoalResolver | None = None,
        warning_sink: Callable[[str], None] | None = None,
    ) -> None:
        self._data_source = data_source
        self._settings = settings_source
        self._profile_source = profile_source
        self._running_goal_resolver = running_goal_resolver or RunningGoalResolver(
            settings_source=settings_source
        )
        self._warning_sink = warning_sink or (lambda _message: None)

    def assemble(self, *, generation_date: date) -> PlanGenerationContext:
        target = current_target()
        if target is not None:
            return self.assemble_for_profile(
                generation_date=generation_date, profile_id=target.profile_id
            )
        profile = self._resolve_athlete_profile()
        return self._snapshot(
            profile, generation_date, "settings" if profile.id is None else "default"
        )

    def assemble_for_profile(
        self, *, generation_date: date, profile_id: int
    ) -> PlanGenerationContext:
        target = current_target()
        if target and target.profile_id != profile_id:
            raise ValueError("Command and requested generation profile disagree")
        profile = self._resolve_exact_profile(profile_id)
        if target:
            if not profile.is_active:
                raise ValueError("Inactive command profile")
            profile = replace(profile, timezone=target.timezone_name)
        return self._snapshot(
            profile, generation_date, "command" if target else "aggregate"
        )

    def _snapshot(
        self, profile: UserProfile, generation_date: date, selection: Selection
    ) -> PlanGenerationContext:
        target = current_target()
        command_day = target.local_date if target else None
        end_date = observation_end(generation_date, command_day)
        athlete_ref = AthleteReference(profile.id, profile.slug)
        switch = switch_for(self._data_source, profile.id)
        if switch:
            training_maxes, lift_sources, assessments = {}, {}, {}
            tm_source = PlanGenerationSource.PERSISTED_PROFILE_TRAINING_MAX
            detail = "strength programming disabled"
        elif profile.id is None:
            training_maxes = dict(self._data_source.get_latest_training_maxes())
            tm_source = PlanGenerationSource.PERSISTED_TRAINING_MAXES
            lift_sources = dict.fromkeys(training_maxes, tm_source)
            assessments = {}
            detail = "latest null-owned training max by lift"
        else:
            training_maxes, lift_sources, assessments = (
                self._load_profile_training_maxes(profile.id)
            )
            tm_source = PlanGenerationSource.PERSISTED_PROFILE_TRAINING_MAX
            detail = f"effective per-lift training maxes: {len(training_maxes)} profile-owned, 0 legacy fallback"

        health, health_provenance = self._load_health_observations(
            profile, end_date=end_date
        )
        running, running_provenance = self._load_running_observations(
            profile, end_date=end_date
        )
        goal = self._running_goal_resolver.resolve(athlete_ref)
        history = ProfileWorkoutReader(
            self._data_source, profile, end_date - timedelta(days=LOAD_DAYS - 1), end_date
        )
        return PlanGenerationContext(
            athlete_ref=athlete_ref,
            generation_date=generation_date,
            timezone_name=profile.timezone,
            command_day=command_day,
            command_id=target.id if target else None,
            selection=selection,
            running_goal=goal.running_goal,
            strength=StrengthWindow("unavailable") if switch else self._strength_window(history),
            observed_history=history.completed() if profile.id is not None else None,
            training_maxes=training_maxes,
            recent_health_observations=tuple(health),
            recent_running_observations=tuple(running),
            provenance=PlanGenerationContextProvenance(
                athlete_ref=PlanGenerationInputProvenance(
                    source=PlanGenerationSource.PERSISTED_PROFILE
                    if profile.id is not None
                    else PlanGenerationSource.LEGACY_SETTINGS,
                    available=True,
                    detail=selection,
                    record_count=1,
                ),
                generation_date=PlanGenerationInputProvenance(
                    source=PlanGenerationSource.REQUEST_ARGUMENT,
                    available=True,
                    detail="plan start date supplied to context assembly",
                ),
                running_goal=goal.provenance,
                training_maxes=PlanGenerationInputProvenance(
                    source=tm_source,
                    revision_verified=bool(assessments),
                    available=True,
                    detail=detail,
                    record_count=len(training_maxes),
                )
                if training_maxes
                else self._missing_provenance(
                    "no eligible training max values returned"
                ),
                recent_health_observations=health_provenance,
                recent_running_observations=running_provenance,
                training_max_lift_sources=lift_sources,
                training_max_assessments=assessments,
            ),
        )

    def _load_profile_training_maxes(
        self,
        profile_id: int,
    ) -> tuple[
        dict[str, float | None], dict[str, PlanGenerationSource], dict[str, str]
    ]:
        # Production returns values and assessment identities under one source lease.
        rows_for = getattr(
            self._data_source, "get_training_max_evidence_for_profile", None
        )
        if callable(rows_for):
            rows = rows_for(profile_id)
            if any(
                row["profile_id"] != profile_id
                or row["ownership_source"] != "profile"
                or not row["source_assessment_id"]
                for row in rows
            ):
                raise ValueError("Training max evidence does not match profile")
            values = {row["lift_code"]: row["tm_kg"] for row in rows}
            return (
                values,
                dict.fromkeys(
                    values, PlanGenerationSource.PERSISTED_PROFILE_TRAINING_MAX
                ),
                {row["lift_code"]: str(row["source_assessment_id"]) for row in rows},
            )

        # Compatibility ports promise an owned-only read. Reject conflicting labels.
        getter = getattr(
            self._data_source, "get_latest_training_maxes_for_profile", None
        )
        if not callable(getter):
            raise ValueError(
                "managed strength generation requires profile-aware training-max reads"
            )
        training_maxes = dict(getter(profile_id))
        source_getter = getattr(
            self._data_source,
            "get_latest_training_max_sources_for_profile",
            None,
        )
        raw_sources = dict(source_getter(profile_id)) if callable(source_getter) else {}
        training_maxes = {
            key: value
            for key, value in training_maxes.items()
            if not callable(source_getter) or raw_sources.get(key) == "profile"
        }
        return (
            training_maxes,
            dict.fromkeys(
                training_maxes, PlanGenerationSource.PERSISTED_PROFILE_TRAINING_MAX
            ),
            {},
        )

    def _strength_window(self, history: ProfileWorkoutReader) -> StrengthWindow:
        if history.profile.id is None or not callable(
            getattr(self._data_source, "get_strength_facts_for_profile", None)
        ):
            return StrengthWindow()
        try:
            facts = history.strength()
            connection = facts.get("connection_id")
            status = facts["load_status"]
            if status not in {"available", "empty", "unsupported", "partial", "stale", "unavailable"}:
                return StrengthWindow("unavailable")
            if status != "available":
                return StrengthWindow(status, connection_id=connection)
            rows = facts["workouts"]
            if not rows:
                return StrengthWindow("empty", connection_id=connection)
            kg = float(facts["workload_kg"])
            if not isfinite(kg) or kg < 0 or any(
                row["volume_kg"] is None or row["reps"] <= 0 for row in rows
            ):
                return StrengthWindow("partial", connection_id=connection)
            return StrengthWindow("available", kg, connection, len(rows))
        except Exception:
            return StrengthWindow("unavailable")

    def _load_health_observations(
        self,
        profile: UserProfile,
        *,
        end_date: date,
    ) -> tuple[list[dict[str, Any]], PlanGenerationInputProvenance]:
        if not callable(
            getattr(self._data_source, "get_health_history_for_profile", None)
        ):
            return [], self._missing_provenance(
                "health observation reader unavailable", supported=False
            )
        try:
            observations = ProfileHealthReader(
                self._data_source,
                profile,
                target_date=end_date,
                include_global_strength=False,
            ).get_historical_metrics(HISTORY_DAYS)
        except Exception as exc:  # pragma: no cover - environment specific
            self._warning_sink(
                "Running planner could not load profile-scoped health metrics "
                f"({type(exc).__name__})."
            )
            return [], self._missing_provenance(
                f"health observation read failed: {type(exc).__name__}"
            )
        return observations, PlanGenerationInputProvenance(
            source=PlanGenerationSource.PROFILE_SCOPED_HEALTH_OBSERVATIONS,
            available=bool(observations),
            detail=(
                f"authorized source-level health rows from the {HISTORY_DAYS}-day "
                f"window ending {end_date.isoformat()}"
            ),
            latest_day=max((row["date"] for row in observations), default=None),
            record_count=len(observations),
        )

    def _load_running_observations(
        self,
        profile: UserProfile,
        *,
        end_date: date,
    ) -> tuple[list[dict[str, Any]], PlanGenerationInputProvenance]:
        if not callable(
            getattr(
                self._data_source,
                "get_recent_running_workouts_for_profile",
                None,
            )
        ):
            return [], self._missing_provenance(
                "profile-scoped running observation reader unavailable", supported=False
            )
        try:
            observations = ProfileRunningReader(
                self._data_source,
                profile,
            ).get_recent_running_workouts(
                days=HISTORY_DAYS,
                end_date=end_date,
            )
            start = end_date - timedelta(days=HISTORY_DAYS - 1)
            observations = [
                row
                for row in observations
                if start <= row.get("workout_date", row.get("date")) <= end_date
            ]
        except Exception as exc:  # pragma: no cover - environment specific
            self._warning_sink(
                "Running planner could not load profile-scoped run workouts "
                f"({type(exc).__name__})."
            )
            return [], self._missing_provenance(
                f"running observation read failed: {type(exc).__name__}"
            )
        return observations, PlanGenerationInputProvenance(
            source=(
                PlanGenerationSource.PROFILE_SCOPED_STRUCTURED_RUNNING_OBSERVATIONS
            ),
            available=bool(observations),
            detail=(
                "authorized source-level provider running workouts from the "
                f"{HISTORY_DAYS}-day window ending "
                f"{end_date.isoformat()}"
            ),
            latest_day=max(
                (row.get("workout_date", row.get("date")) for row in observations),
                default=None,
            ),
            record_count=len(observations),
        )

    def _resolve_athlete_profile(self) -> UserProfile:
        if self._profile_source is not None:
            try:
                profile = self._profile_source.get_default_profile()
            except Exception as exc:
                raise ValueError(
                    "Persisted profile resolution failed; legacy personal facts are ineligible"
                ) from exc
            if profile is not None:
                if (
                    type(profile.id) is not int
                    or profile.id < 1
                    or not profile.is_active
                    or not profile.is_default
                ):
                    raise ValueError("Invalid persisted default profile")
                return profile
        return profile_from_settings(self._settings)

    def _resolve_exact_profile(self, profile_id: int) -> UserProfile:
        if type(profile_id) is not int or profile_id < 1:
            raise ValueError("A positive persisted profile ID is required")
        if self._profile_source is None:
            raise ValueError(
                "managed strength generation requires an available persisted profile"
            )
        loader = getattr(self._profile_source, "get_profile_by_id", None)
        if not callable(loader):
            raise ValueError(
                "managed strength generation requires exact profile lookup"
            )
        try:
            profile = loader(profile_id)
        except Exception as exc:  # pragma: no cover - environment specific
            raise ValueError(
                "managed strength generation could not resolve its persisted profile"
            ) from exc
        if profile is None or profile.id != profile_id or not profile.is_active:
            raise ValueError(
                "managed strength generation could not resolve its persisted profile"
            )
        return profile

    @staticmethod
    def _missing_provenance(
        detail: str, *, supported: bool = True
    ) -> PlanGenerationInputProvenance:
        return PlanGenerationInputProvenance(
            source=PlanGenerationSource.MISSING_UNAVAILABLE,
            available=False,
            supported=supported,
            detail=detail,
        )


__all__ = [
    "DefaultProfileSource",
    "LegacyPlanGenerationContextAssembler",
    "PlanGenerationContextAssembler",
    "PlanGenerationDataSource",
]
