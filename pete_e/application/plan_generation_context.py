"""Read-only assembly boundary for current plan-generation inputs."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Callable, Mapping, Protocol

from pete_e.application.profile_health import ProfileHealthReader
from pete_e.application.profile_running import ProfileRunningReader
from pete_e.application.running_goal import RunningGoalResolver
from pete_e.domain.plan_generation_context import (
    AthleteReference,
    PlanGenerationContext,
    PlanGenerationContextProvenance,
    PlanGenerationInputProvenance,
    PlanGenerationSource,
)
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
    """Gather the exact legacy inputs currently consumed by PlanService."""

    HEALTH_HISTORY_ROWS = 180
    RUNNING_HISTORY_DAYS = 180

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
        from pete_e.domain.command_target import current_target
        target = current_target()
        if target is not None:
            return self.assemble_for_profile(generation_date=generation_date, profile_id=target.profile_id)
        profile, athlete_ref, athlete_provenance = self._resolve_athlete_profile()
        if athlete_ref.profile_id is not None:
            return self.assemble_for_profile(
                generation_date=generation_date, profile_id=athlete_ref.profile_id
            )
        training_maxes = dict(self._data_source.get_latest_training_maxes())
        running_end_date = generation_date - timedelta(days=1)
        health, health_provenance = self._load_health_observations(
            profile,
            end_date=running_end_date,
        )
        running, running_provenance = self._load_running_observations(
            profile,
            end_date=running_end_date
        )
        resolved_running_goal = self._running_goal_resolver.resolve(athlete_ref)

        return PlanGenerationContext(
            athlete_ref=athlete_ref,
            generation_date=generation_date,
            running_goal=resolved_running_goal.running_goal,
            training_maxes=training_maxes,
            recent_health_observations=tuple(health),
            recent_running_observations=tuple(running),
            provenance=PlanGenerationContextProvenance(
                athlete_ref=athlete_provenance,
                generation_date=PlanGenerationInputProvenance(
                    source=PlanGenerationSource.REQUEST_ARGUMENT,
                    available=True,
                    detail="plan start date supplied to context assembly",
                ),
                running_goal=resolved_running_goal.provenance,
                training_maxes=PlanGenerationInputProvenance(
                    source=(
                        PlanGenerationSource.PERSISTED_TRAINING_MAXES
                        if training_maxes
                        else PlanGenerationSource.MISSING_UNAVAILABLE
                    ),
                    available=bool(training_maxes),
                    detail=(
                        "latest persisted training max by lift"
                        if training_maxes
                        else "no persisted training max values returned"
                    ),
                    record_count=len(training_maxes),
                ),
                recent_health_observations=health_provenance,
                recent_running_observations=running_provenance,
                training_max_lift_sources={
                    lift_code: PlanGenerationSource.PERSISTED_TRAINING_MAXES
                    for lift_code in training_maxes
                },
            ),
        )

    def assemble_for_profile(
        self,
        *,
        generation_date: date,
        profile_id: int,
    ) -> PlanGenerationContext:
        """Assemble managed inputs for one already-persisted episode profile."""

        profile, athlete_ref, athlete_provenance = self._resolve_exact_profile(
            profile_id
        )
        if athlete_ref.profile_id is None:
            raise ValueError(
                "managed strength generation requires an available persisted profile"
            )

        training_maxes, lift_sources = self._load_profile_training_maxes(profile_id)
        running_end_date = generation_date - timedelta(days=1)
        health, health_provenance = self._load_health_observations(
            profile,
            end_date=running_end_date,
        )
        running, running_provenance = self._load_running_observations(
            profile,
            end_date=running_end_date
        )
        resolved_running_goal = self._running_goal_resolver.resolve(athlete_ref)
        profile_count = sum(
            source is PlanGenerationSource.PERSISTED_PROFILE_TRAINING_MAX
            for source in lift_sources.values()
        )
        fallback_count = sum(
            source is PlanGenerationSource.LEGACY_TRAINING_MAX_FALLBACK
            for source in lift_sources.values()
        )

        if not training_maxes:
            training_max_provenance = self._missing_provenance(
                "no current source-verified profile training max values returned"
            )
        else:
            training_max_provenance = PlanGenerationInputProvenance(
                source=(
                    PlanGenerationSource.PERSISTED_PROFILE_TRAINING_MAX
                    if profile_count
                    else PlanGenerationSource.LEGACY_TRAINING_MAX_FALLBACK
                    if fallback_count
                    else PlanGenerationSource.PERSISTED_TRAINING_MAXES
                ),
                available=True,
                detail=(
                    f"effective per-lift training maxes: {profile_count} profile-owned, "
                    f"{fallback_count} legacy fallback"
                ),
                record_count=len(training_maxes),
            )

        return PlanGenerationContext(
            athlete_ref=athlete_ref,
            generation_date=generation_date,
            running_goal=resolved_running_goal.running_goal,
            training_maxes=training_maxes,
            recent_health_observations=tuple(health),
            recent_running_observations=tuple(running),
            provenance=PlanGenerationContextProvenance(
                athlete_ref=athlete_provenance,
                generation_date=PlanGenerationInputProvenance(
                    source=PlanGenerationSource.REQUEST_ARGUMENT,
                    available=True,
                    detail="plan start date supplied to context assembly",
                ),
                running_goal=resolved_running_goal.provenance,
                training_maxes=training_max_provenance,
                recent_health_observations=health_provenance,
                recent_running_observations=running_provenance,
                training_max_lift_sources=lift_sources,
            ),
        )

    def _load_profile_training_maxes(
        self,
        profile_id: int,
    ) -> tuple[dict[str, float | None], dict[str, PlanGenerationSource]]:
        getter = getattr(self._data_source, "get_latest_training_maxes_for_profile", None)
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
            if raw_sources.get(key) != "legacy_fallback"
        }
        source_by_name = {
            "profile": PlanGenerationSource.PERSISTED_PROFILE_TRAINING_MAX,
            "legacy_fallback": PlanGenerationSource.LEGACY_TRAINING_MAX_FALLBACK,
        }
        lift_sources = {
            lift_code: source_by_name.get(
                str(raw_sources.get(lift_code)),
                PlanGenerationSource.PERSISTED_TRAINING_MAXES,
            )
            for lift_code in training_maxes
        }
        return training_maxes, lift_sources

    def _load_health_observations(
        self,
        profile: UserProfile,
        *,
        end_date: date,
    ) -> tuple[list[dict[str, Any]], PlanGenerationInputProvenance]:
        if not callable(
            getattr(self._data_source, "get_health_history_for_profile", None)
        ):
            return [], self._missing_provenance("health observation reader unavailable")
        try:
            observations = ProfileHealthReader(
                self._data_source,
                profile,
                target_date=end_date,
                include_global_strength=False,
            ).get_historical_metrics(self.HEALTH_HISTORY_ROWS)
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
                f"authorized source-level health rows from the {self.HEALTH_HISTORY_ROWS}-day "
                f"window ending {end_date.isoformat()}"
            ),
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
                "profile-scoped running observation reader unavailable"
            )
        try:
            observations = ProfileRunningReader(
                self._data_source,
                profile,
            ).get_recent_running_workouts(
                days=self.RUNNING_HISTORY_DAYS,
                end_date=end_date,
            )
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
                f"{self.RUNNING_HISTORY_DAYS}-day window ending "
                f"{end_date.isoformat()}"
            ),
            record_count=len(observations),
        )

    def _resolve_athlete_profile(
        self,
    ) -> tuple[UserProfile, AthleteReference, PlanGenerationInputProvenance]:
        if self._profile_source is not None:
            try:
                profile = self._profile_source.get_default_profile()
            except Exception as exc:
                raise ValueError(
                    "Persisted profile resolution failed; legacy personal facts are ineligible"
                ) from exc
            else:
                if profile is not None:
                    return (
                        profile,
                        AthleteReference(
                            profile_id=profile.id,
                            profile_slug=profile.slug,
                        ),
                        PlanGenerationInputProvenance(
                            source=PlanGenerationSource.PERSISTED_PROFILE,
                            available=True,
                            detail="persisted active default athlete profile",
                            record_count=1,
                        ),
                    )

        fallback = profile_from_settings(self._settings)
        return (
            fallback,
            AthleteReference(profile_id=fallback.id, profile_slug=fallback.slug),
            PlanGenerationInputProvenance(
                source=PlanGenerationSource.LEGACY_SETTINGS,
                available=True,
                detail="legacy default profile settings fallback",
                record_count=1,
            ),
        )

    def _resolve_exact_profile(
        self,
        profile_id: int,
    ) -> tuple[UserProfile, AthleteReference, PlanGenerationInputProvenance]:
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
        if profile is None or profile.id != profile_id:
            raise ValueError(
                "managed strength generation could not resolve its persisted profile"
            )
        return (
            profile,
            AthleteReference(profile_id=profile.id, profile_slug=profile.slug),
            PlanGenerationInputProvenance(
                source=PlanGenerationSource.PERSISTED_PROFILE,
                available=True,
                detail="persisted profile inherited from the managed aggregate",
                record_count=1,
            ),
        )

    @staticmethod
    def _missing_provenance(detail: str) -> PlanGenerationInputProvenance:
        return PlanGenerationInputProvenance(
            source=PlanGenerationSource.MISSING_UNAVAILABLE,
            available=False,
            detail=detail,
            record_count=0,
        )


__all__ = [
    "DefaultProfileSource",
    "LegacyPlanGenerationContextAssembler",
    "PlanGenerationContextAssembler",
    "PlanGenerationDataSource",
]
