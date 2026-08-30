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
from pete_e.domain.running_planner import RunningGoal


class PlanGenerationContextAssembler(Protocol):
    """Application port for creating one immutable generation snapshot."""

    def assemble(self, *, generation_date: date) -> PlanGenerationContext: ...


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
        warning_sink: Callable[[str], None] | None = None,
    ) -> None:
        self._data_source = data_source
        self._settings = settings_source
        self._profile_source = profile_source
        self._warning_sink = warning_sink or (lambda _message: None)

    def assemble(self, *, generation_date: date) -> PlanGenerationContext:
        training_maxes = dict(self._data_source.get_latest_training_maxes())
        health, health_provenance = self._load_health_observations()
        running_end_date = generation_date - timedelta(days=1)
        running, running_provenance = self._load_running_observations(
            end_date=running_end_date
        )
        running_goal = self._running_goal_from_settings()
        athlete_ref, athlete_provenance = self._resolve_athlete_ref()

        return PlanGenerationContext(
            athlete_ref=athlete_ref,
            generation_date=generation_date,
            running_goal=running_goal,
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
                running_goal=PlanGenerationInputProvenance(
                    source=PlanGenerationSource.LEGACY_SETTINGS,
                    available=True,
                    detail="global settings (environment value or code default)",
                ),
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
            ),
        )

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

    def _running_goal_from_settings(self) -> RunningGoal:
        return RunningGoal(
            target_race=getattr(self._settings, "RUNNING_TARGET_RACE", "marathon"),
            race_date=getattr(self._settings, "RUNNING_RACE_DATE", None),
            target_time=getattr(self._settings, "RUNNING_TARGET_TIME", None),
            weight_loss_target_kg=getattr(
                self._settings, "RUNNING_WEIGHT_LOSS_TARGET_KG", None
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
