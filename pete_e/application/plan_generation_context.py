"""Read-only assembly boundary for current plan-generation inputs."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Callable, Mapping, Protocol

from pete_e.domain.plan_generation_context import (
    AthleteReference,
    PlanGenerationContext,
    PlanGenerationContextProvenance,
    PlanGenerationInputProvenance,
    PlanGenerationSource,
)
from pete_e.domain.profile import UserProfile, profile_from_settings
from pete_e.application.running_goal import RunningGoalResolver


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
    """Read-only source for the current application's default athlete profile."""

    def get_default_profile(self) -> UserProfile | None: ...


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
        training_maxes = dict(self._data_source.get_latest_training_maxes())
        health, health_provenance = self._load_health_observations()
        running_end_date = generation_date - timedelta(days=1)
        running, running_provenance = self._load_running_observations(
            end_date=running_end_date
        )
        athlete_ref, athlete_provenance = self._resolve_athlete_ref()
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

        athlete_ref, athlete_provenance = self._resolve_athlete_ref()
        if (
            athlete_provenance.source is not PlanGenerationSource.PERSISTED_PROFILE
            or athlete_ref.profile_id is None
            or int(athlete_ref.profile_id) != profile_id
        ):
            raise ValueError(
                "managed strength generation requires the requested persisted profile "
                "to be the active profile context"
            )

        training_maxes, lift_sources = self._load_profile_training_maxes(profile_id)
        health, health_provenance = self._load_health_observations()
        running_end_date = generation_date - timedelta(days=1)
        running, running_provenance = self._load_running_observations(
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
                "no profile-owned or legacy fallback training max values returned"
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
    ) -> tuple[list[dict[str, Any]], PlanGenerationInputProvenance]:
        loader = getattr(self._data_source, "get_historical_metrics", None)
        if not callable(loader):
            return [], self._missing_provenance("health observation reader unavailable")
        try:
            observations = list(loader(self.HEALTH_HISTORY_ROWS) or [])
        except Exception as exc:  # pragma: no cover - environment specific
            self._warning_sink(f"Running planner could not load health metrics: {exc}")
            return [], self._missing_provenance(
                f"health observation read failed: {type(exc).__name__}"
            )
        return observations, PlanGenerationInputProvenance(
            source=PlanGenerationSource.PERSISTED_PROVIDER_OBSERVATIONS,
            available=bool(observations),
            detail=f"latest {self.HEALTH_HISTORY_ROWS} persisted daily-summary rows",
            record_count=len(observations),
        )

    def _load_running_observations(
        self,
        *,
        end_date: date,
    ) -> tuple[list[dict[str, Any]], PlanGenerationInputProvenance]:
        loader = getattr(self._data_source, "get_recent_running_workouts", None)
        if not callable(loader):
            return [], self._missing_provenance(
                "running observation reader unavailable"
            )
        try:
            observations = list(
                loader(days=self.RUNNING_HISTORY_DAYS, end_date=end_date) or []
            )
        except Exception as exc:  # pragma: no cover - environment specific
            self._warning_sink(
                f"Running planner could not load recent run workouts: {exc}"
            )
            return [], self._missing_provenance(
                f"running observation read failed: {type(exc).__name__}"
            )
        return observations, PlanGenerationInputProvenance(
            source=PlanGenerationSource.PERSISTED_PROVIDER_OBSERVATIONS,
            available=bool(observations),
            detail=(
                f"persisted running workouts from the {self.RUNNING_HISTORY_DAYS}-day "
                f"window ending {end_date.isoformat()}"
            ),
            record_count=len(observations),
        )

    def _resolve_athlete_ref(
        self,
    ) -> tuple[AthleteReference, PlanGenerationInputProvenance]:
        if self._profile_source is not None:
            try:
                profile = self._profile_source.get_default_profile()
            except Exception as exc:  # pragma: no cover - environment specific
                self._warning_sink(
                    "Plan generation could not load the persisted default profile; "
                    f"using the legacy settings profile: {exc}"
                )
            else:
                if profile is not None:
                    return (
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
            AthleteReference(profile_id=fallback.id, profile_slug=fallback.slug),
            PlanGenerationInputProvenance(
                source=PlanGenerationSource.LEGACY_SETTINGS,
                available=True,
                detail="legacy default profile settings fallback",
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
