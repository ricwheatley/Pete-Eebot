"""Tests for the Stage 1 immutable plan-generation input seam."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from datetime import date
from types import SimpleNamespace
from typing import Any

import pytest

from pete_e.application.plan_generation_context import (
    LegacyPlanGenerationContextAssembler,
    PlanGenerationContextAssembler,
)
from pete_e.application.running_goal import RunningGoalRepository, RunningGoalResolver
from pete_e.application.services import PlanService
from pete_e.domain.plan_generation_context import (
    AthleteReference,
    PlanGenerationContext,
    PlanGenerationContextProvenance,
    PlanGenerationInputProvenance,
    PlanGenerationSource,
)
from pete_e.domain.profile import UserProfile
from pete_e.domain.running_planner import RunningGoal
from pete_e.infrastructure.di_container import build_container
from pete_e.infrastructure.postgres_dal import PostgresDal
from pete_e.infrastructure.running_goal_repository import (
    PostgresRunningGoalRepository,
)


GENERATION_DATE = date(2026, 9, 7)
TRAINING_MAXES = {
    "bench": 120.0,
    "squat": 180.0,
    "deadlift": 220.0,
    "ohp": 70.0,
}


def _settings(**overrides: Any) -> SimpleNamespace:
    values = {
        "PETEEEBOT_DEFAULT_PROFILE_SLUG": "default-athlete",
        "PETEEEBOT_DEFAULT_PROFILE_NAME": "Default Athlete",
        "USER_DATE_OF_BIRTH": date(1980, 1, 2),
        "USER_HEIGHT_CM": 180,
        "USER_GOAL_WEIGHT_KG": 80.0,
        "USER_TIMEZONE": "Europe/London",
        "RUNNING_TARGET_RACE": "marathon",
        "RUNNING_RACE_DATE": date(2027, 4, 18),
        "RUNNING_TARGET_TIME": "03:30:00",
        "RUNNING_WEIGHT_LOSS_TARGET_KG": 12.0,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class ReadOnlyDataSource:
    def __init__(self) -> None:
        self.training_maxes = dict(TRAINING_MAXES)
        self.health = [
            {
                "date": date(2026, 9, 6),
                "sleep_total_minutes": 440.0,
                "nested": {"source": "apple"},
            }
        ]
        self.running = [
            {
                "date": date(2026, 9, 5),
                "distance_km": 8.0,
                "samples": [1, 2],
            }
        ]
        self.calls: list[tuple[Any, ...]] = []

    def get_latest_training_maxes_for_profile(self, profile_id):
        self.calls.append(("profile_training_maxes", profile_id))
        return self.training_maxes

    def get_latest_training_max_sources_for_profile(self, profile_id):
        return {key: "profile" for key in self.training_maxes}

    def get_latest_training_maxes(self) -> dict[str, float]:
        self.calls.append(("training_maxes",))
        return self.training_maxes

    def get_health_history_for_profile(
        self,
        profile_id: int | None,
        start_date: date,
        end_date: date,
        *,
        timezone_name: str,
    ) -> list[dict[str, Any]]:
        self.calls.append(
            ("profile_health", profile_id, start_date, end_date, timezone_name)
        )
        return self.health

    def get_historical_metrics(
        self, _days: int
    ) -> list[dict[str, Any]]:  # pragma: no cover - guard
        raise AssertionError("profile-aware planning must not query global health")

    def get_recent_running_workouts_for_profile(
        self,
        profile_id: int | None,
        *,
        days: int,
        end_date: date,
    ) -> list[dict[str, Any]]:
        self.calls.append(("profile_running", profile_id, days, end_date))
        return self.running

    def get_recent_running_workouts(self, **_kwargs: Any):  # pragma: no cover - guard
        raise AssertionError("profile-aware planning must not query global running")

    def save_full_plan(self, _payload: object) -> int:  # pragma: no cover - guard
        raise AssertionError("context assembly must be read-only")


class PersistedProfileSource:
    def __init__(self) -> None:
        self.calls = 0

    def get_default_profile(self) -> UserProfile:
        self.calls += 1
        return self.get_profile_by_id(41)  # type: ignore[return-value]

    def get_profile_by_id(self, profile_id: int) -> UserProfile | None:
        if profile_id != 41:
            return None
        return UserProfile(
            id=41,
            slug="persisted-athlete",
            display_name="Display Name Is Not Identity",
            is_default=True,
        )


def test_assembler_collects_legacy_inputs_with_explicit_provenance() -> None:
    source = ReadOnlyDataSource()
    profile_source = PersistedProfileSource()
    assembler = LegacyPlanGenerationContextAssembler(
        data_source=source,
        settings_source=_settings(),
        profile_source=profile_source,
    )

    context = assembler.assemble(generation_date=GENERATION_DATE)

    assert context.athlete_ref == AthleteReference(
        profile_id=41,
        profile_slug="persisted-athlete",
    )
    assert context.generation_date == GENERATION_DATE
    assert context.running_goal == RunningGoal(
        target_race="marathon",
        race_date=date(2027, 4, 18),
        target_time="03:30:00",
        weight_loss_target_kg=12.0,
    )
    assert context.copy_training_maxes() == TRAINING_MAXES
    assert context.copy_health_observations() == source.health
    assert context.copy_running_observations() == source.running
    assert source.calls == [
        ("profile_training_maxes", 41),
        (
            "profile_health",
            41,
            date(2026, 3, 5),
            date(2026, 9, 6),
            "Europe/London",
        ),
        ("profile_running", 41, 180, date(2026, 9, 6)),
    ]
    assert profile_source.calls == 1

    provenance = context.provenance
    assert provenance.athlete_ref.source is PlanGenerationSource.PERSISTED_PROFILE
    assert provenance.generation_date.source is PlanGenerationSource.REQUEST_ARGUMENT
    assert provenance.running_goal.source is PlanGenerationSource.LEGACY_SETTINGS
    assert (
        provenance.training_maxes.source
        is PlanGenerationSource.PERSISTED_PROFILE_TRAINING_MAX
    )
    assert provenance.training_maxes.record_count == 4
    assert (
        provenance.recent_health_observations.source
        is PlanGenerationSource.PROFILE_SCOPED_HEALTH_OBSERVATIONS
    )
    assert provenance.recent_health_observations.record_count == 1
    assert provenance.recent_running_observations.record_count == 1


def test_assembler_resolves_profile_before_reading_its_persisted_goal() -> None:
    events: list[tuple[str, int | None]] = []

    class OrderedProfileSource(PersistedProfileSource):
        def get_default_profile(self) -> UserProfile:
            profile = super().get_default_profile()
            events.append(("profile", profile.id))
            return profile

    class ReadOnlyGoalRepository:
        def get_for_profile(self, profile_id: int) -> RunningGoal:
            events.append(("goal", profile_id))
            return RunningGoal(
                target_race=None,
                race_date=None,
                target_time="00:40:00",
                weight_loss_target_kg=None,
            )

    context = LegacyPlanGenerationContextAssembler(
        data_source=ReadOnlyDataSource(),
        settings_source=_settings(RUNNING_TARGET_TIME="settings-must-not-merge"),
        profile_source=OrderedProfileSource(),
        running_goal_resolver=RunningGoalResolver(
            settings_source=_settings(),
            repository=ReadOnlyGoalRepository(),
        ),
    ).assemble(generation_date=GENERATION_DATE)

    assert events == [("profile", 41), ("goal", 41)]
    assert context.running_goal == RunningGoal(target_time="00:40:00")
    assert (
        context.provenance.running_goal.source
        is PlanGenerationSource.PERSISTED_RUNNING_GOAL
    )


def test_profile_assembly_excludes_legacy_tms_with_lift_provenance() -> None:
    events: list[tuple[Any, ...]] = []

    class ProfileSource(PersistedProfileSource):
        def get_default_profile(self) -> UserProfile:
            profile = super().get_default_profile()
            events.append(("profile", profile.id))
            return profile

    class ProfileTmSource(ReadOnlyDataSource):
        def get_latest_training_maxes(self) -> dict[str, float]:
            raise AssertionError("managed assembly must not use the global TM reader")

        def get_latest_training_maxes_for_profile(
            self,
            profile_id: int,
        ) -> dict[str, float]:
            events.append(("profile_tms", profile_id))
            return {
                "bench": 130.0,
                "squat": 180.0,
                "deadlift": 220.0,
                "ohp": 70.0,
            }

        def get_latest_training_max_sources_for_profile(
            self,
            profile_id: int,
        ) -> dict[str, str]:
            events.append(("tm_sources", profile_id))
            return {
                "bench": "profile",
                "squat": "legacy_fallback",
                "deadlift": "legacy_fallback",
                "ohp": "profile",
            }

    context = LegacyPlanGenerationContextAssembler(
        data_source=ProfileTmSource(),
        settings_source=_settings(),
        profile_source=ProfileSource(),
    ).assemble_for_profile(generation_date=GENERATION_DATE, profile_id=41)

    assert events[:2] == [
        ("profile_tms", 41),
        ("tm_sources", 41),
    ]
    assert context.copy_training_maxes() == {"bench": 130.0, "ohp": 70.0}
    assert context.provenance.training_max_lift_sources == {
        "bench": PlanGenerationSource.PERSISTED_PROFILE_TRAINING_MAX,
        "ohp": PlanGenerationSource.PERSISTED_PROFILE_TRAINING_MAX,
    }
    assert (
        context.provenance.training_maxes.source
        is PlanGenerationSource.PERSISTED_PROFILE_TRAINING_MAX
    )
    assert (
        "2 profile-owned, 0 legacy fallback" in context.provenance.training_maxes.detail
    )
    with pytest.raises(TypeError):
        context.provenance.training_max_lift_sources["bench"] = (  # type: ignore[index]
            PlanGenerationSource.PERSISTED_TRAINING_MAXES
        )


def test_managed_assembly_keeps_episode_owner_when_another_profile_is_default() -> None:
    events: list[tuple[Any, ...]] = []

    class ExactProfileSource:
        def get_default_profile(self) -> UserProfile:
            events.append(("unexpected_default", 99))
            return UserProfile(id=99, slug="new-default", display_name="New default")

        def get_profile_by_id(self, profile_id: int) -> UserProfile | None:
            events.append(("profile", profile_id))
            if profile_id != 41:
                return None
            return UserProfile(
                id=41,
                slug="episode-owner",
                display_name="Episode owner",
                timezone="Europe/London",
                is_default=False,
            )

    class ExactDataSource(ReadOnlyDataSource):
        def get_latest_training_maxes_for_profile(self, profile_id: int):
            events.append(("training_maxes", profile_id))
            return dict(TRAINING_MAXES)

        def get_latest_training_max_sources_for_profile(self, profile_id: int):
            return {lift: "profile" for lift in TRAINING_MAXES}

        def get_health_history_for_profile(
            self,
            profile_id: int | None,
            start_date: date,
            end_date: date,
            *,
            timezone_name: str,
        ) -> list[dict[str, Any]]:
            events.append(("health", profile_id))
            return [
                {
                    "date": end_date,
                    "sleep_total_minutes": 410.0,
                    "health_owner": profile_id,
                }
            ]

        def get_recent_running_workouts_for_profile(
            self,
            profile_id: int | None,
            *,
            days: int,
            end_date: date,
        ):
            events.append(("running", profile_id))
            return [{"date": end_date, "distance_km": 8.0, "scope": profile_id}]

    class GoalRepository:
        def get_for_profile(self, profile_id: int) -> RunningGoal:
            events.append(("goal", profile_id))
            return RunningGoal(target_race="10k")

    context = LegacyPlanGenerationContextAssembler(
        data_source=ExactDataSource(),
        settings_source=_settings(),
        profile_source=ExactProfileSource(),
        running_goal_resolver=RunningGoalResolver(
            settings_source=_settings(),
            repository=GoalRepository(),
        ),
    ).assemble_for_profile(generation_date=GENERATION_DATE, profile_id=41)

    assert context.athlete_ref.profile_id == 41
    assert context.copy_health_observations()[0]["health_owner"] == 41
    assert context.copy_running_observations()[0]["scope"] == 41
    assert ("unexpected_default", 99) not in events
    assert events.index(("profile", 41)) < events.index(("health", 41))
    assert events.index(("profile", 41)) < events.index(("running", 41))
    assert ("training_maxes", 41) in events
    assert ("goal", 41) in events


def test_settings_only_assembly_reads_only_the_null_owned_health_lane() -> None:
    source = ReadOnlyDataSource()

    context = LegacyPlanGenerationContextAssembler(
        data_source=source,
        settings_source=_settings(),
    ).assemble(generation_date=GENERATION_DATE)

    health_call = next(call for call in source.calls if call[0] == "profile_health")
    running_call = next(call for call in source.calls if call[0] == "profile_running")
    assert health_call[1] is None
    assert running_call[1] is None
    assert context.athlete_ref.profile_id is None
    assert (
        context.provenance.recent_health_observations.source
        is PlanGenerationSource.PROFILE_SCOPED_HEALTH_OBSERVATIONS
    )


def test_optional_scoped_health_failure_never_uses_global_summary_history() -> None:
    warnings: list[str] = []

    class FailingHealthSource(ReadOnlyDataSource):
        def get_health_history_for_profile(self, *args: Any, **kwargs: Any):
            raise OSError("scoped health unavailable")

    context = LegacyPlanGenerationContextAssembler(
        data_source=FailingHealthSource(),
        settings_source=_settings(),
        warning_sink=warnings.append,
    ).assemble(generation_date=GENERATION_DATE)

    assert context.copy_health_observations() == []
    assert (
        context.provenance.recent_health_observations.source
        is PlanGenerationSource.MISSING_UNAVAILABLE
    )
    assert warnings and "profile-scoped health" in warnings[0]


def test_optional_scoped_running_failure_never_uses_global_workout_history() -> None:
    warnings: list[str] = []

    class FailingRunningSource(ReadOnlyDataSource):
        def get_recent_running_workouts_for_profile(self, *args: Any, **kwargs: Any):
            raise OSError("scoped running unavailable")

        def get_recent_running_workouts(self, **_kwargs: Any):  # pragma: no cover
            raise AssertionError("scoped running failure must not query global history")

    context = LegacyPlanGenerationContextAssembler(
        data_source=FailingRunningSource(),
        settings_source=_settings(),
        warning_sink=warnings.append,
    ).assemble(generation_date=GENERATION_DATE)

    assert context.copy_running_observations() == []
    assert (
        context.provenance.recent_running_observations.source
        is PlanGenerationSource.MISSING_UNAVAILABLE
    )
    assert warnings and "profile-scoped run workouts" in warnings[0]


def test_profile_assembly_rejects_settings_only_identity() -> None:
    assembler = LegacyPlanGenerationContextAssembler(
        data_source=ReadOnlyDataSource(),
        settings_source=_settings(),
    )

    with pytest.raises(ValueError, match="persisted profile"):
        assembler.assemble_for_profile(
            generation_date=GENERATION_DATE,
            profile_id=41,
        )


def test_context_is_defensively_and_recursively_immutable() -> None:
    source = ReadOnlyDataSource()
    context = LegacyPlanGenerationContextAssembler(
        data_source=source,
        settings_source=_settings(),
    ).assemble(generation_date=GENERATION_DATE)

    source.training_maxes["bench"] = 1.0
    source.health[0]["nested"]["source"] = "changed"
    source.running[0]["samples"].append(3)

    assert context.training_maxes["bench"] == 120.0
    assert context.recent_health_observations[0]["nested"]["source"] == "apple"
    assert context.recent_running_observations[0]["samples"] == (1, 2)

    with pytest.raises(FrozenInstanceError):
        context.generation_date = date(2026, 9, 8)  # type: ignore[misc]
    with pytest.raises(TypeError):
        context.training_maxes["bench"] = 1.0  # type: ignore[index]
    with pytest.raises(TypeError):
        context.recent_health_observations[0]["date"] = date.today()  # type: ignore[index]

    mutable_health = context.copy_health_observations()
    mutable_health[0]["nested"]["source"] = "mutable-copy"
    assert context.recent_health_observations[0]["nested"]["source"] == "apple"


def test_default_profile_lookup_failure_cannot_select_null_owned_personal_facts():
    class FailedProfileSource:
        def get_default_profile(self):
            raise OSError("profile repository unavailable")

    class ForbiddenLegacySource:
        def get_latest_training_maxes(self):
            pytest.fail("profile selection failure cannot authorize null-owned maxima")

    assembler = LegacyPlanGenerationContextAssembler(
        data_source=ForbiddenLegacySource(),
        settings_source=_settings(),
        profile_source=FailedProfileSource(),
    )
    with pytest.raises(ValueError, match="Persisted profile resolution failed"):
        assembler.assemble(generation_date=GENERATION_DATE)


def test_assembler_preserves_legacy_fallbacks_and_marks_missing_inputs() -> None:
    class MinimumSource:
        def get_latest_training_maxes(self) -> dict[str, float]:
            return {}

    context = LegacyPlanGenerationContextAssembler(
        data_source=MinimumSource(),
        settings_source=_settings(
            PETEEEBOT_DEFAULT_PROFILE_SLUG="settings-athlete",
            RUNNING_TARGET_RACE="half_marathon",
            RUNNING_RACE_DATE=None,
            RUNNING_TARGET_TIME=None,
            RUNNING_WEIGHT_LOSS_TARGET_KG=None,
        ),
    ).assemble(generation_date=GENERATION_DATE)

    assert context.athlete_ref == AthleteReference(
        profile_id=None,
        profile_slug="settings-athlete",
    )
    assert context.running_goal == RunningGoal(target_race="half_marathon")
    assert context.copy_training_maxes() == {}
    assert context.copy_health_observations() == []
    assert context.copy_running_observations() == []
    assert context.provenance.athlete_ref.source is PlanGenerationSource.LEGACY_SETTINGS
    assert (
        context.provenance.training_maxes.source
        is PlanGenerationSource.MISSING_UNAVAILABLE
    )
    assert (
        context.provenance.recent_health_observations.source
        is PlanGenerationSource.MISSING_UNAVAILABLE
    )
    assert (
        context.provenance.recent_running_observations.source
        is PlanGenerationSource.MISSING_UNAVAILABLE
    )


def _test_context() -> PlanGenerationContext:
    present = PlanGenerationInputProvenance(
        source=(PlanGenerationSource.PROFILE_SCOPED_STRUCTURED_RUNNING_OBSERVATIONS),
        available=True,
        detail="test",
        record_count=1,
    )
    health = PlanGenerationInputProvenance(
        source=PlanGenerationSource.PROFILE_SCOPED_HEALTH_OBSERVATIONS,
        available=True,
        detail="authorized source rows",
        record_count=1,
    )
    return PlanGenerationContext(
        athlete_ref=AthleteReference(profile_id=9, profile_slug="athlete-9"),
        generation_date=GENERATION_DATE,
        running_goal=RunningGoal(target_race="10k"),
        training_maxes=TRAINING_MAXES,
        recent_health_observations=({"date": date(2026, 9, 6)},),
        recent_running_observations=({"date": date(2026, 9, 5), "distance_km": 5.0},),
        provenance=PlanGenerationContextProvenance(
            athlete_ref=present,
            generation_date=present,
            running_goal=present,
            training_maxes=present,
            recent_health_observations=health,
            recent_running_observations=present,
        ),
    )


@pytest.mark.parametrize(
    "method",
    ["create_and_persist_531_block", "create_and_persist_strength_test_week"],
)
def test_new_owned_profile_cannot_bootstrap_percentage_plans_from_legacy_maxima(method):
    from pete_e.domain.prescription_validation import PrescriptionValidationError

    class NoOwnedMaxima(ReadOnlyDataSource):
        def get_latest_training_maxes_for_profile(self, profile_id):
            assert profile_id == 41
            return {}

        def get_latest_training_maxes(self):
            pytest.fail("owned onboarding cannot borrow legacy maxima")

    source = NoOwnedMaxima()
    assembler = LegacyPlanGenerationContextAssembler(
        data_source=source,
        settings_source=_settings(),
        profile_source=PersistedProfileSource(),
    )
    context = assembler.assemble_for_profile(
        generation_date=GENERATION_DATE, profile_id=41
    )
    assert context.copy_training_maxes() == {}
    with pytest.raises(
        PrescriptionValidationError, match="missing or invalid training max"
    ):
        getattr(PlanService(source, context_assembler=assembler), method)(
            GENERATION_DATE, context=context, managed_profile_id=41
        )


class StubAssembler:
    def __init__(self, context: PlanGenerationContext) -> None:
        self.context = context
        self.calls: list[date] = []

    def assemble(self, *, generation_date: date) -> PlanGenerationContext:
        self.calls.append(generation_date)
        return self.context


class PlanServiceDalGuard:
    def __init__(self) -> None:
        self.saved: dict[str, Any] | None = None

    def get_latest_training_maxes(self) -> dict[str, float]:  # pragma: no cover - guard
        raise AssertionError("PlanService must obtain training maxes from the context")

    def get_historical_metrics(
        self, _days: int
    ) -> list[dict[str, Any]]:  # pragma: no cover - guard
        raise AssertionError("PlanService must obtain health data from the context")

    def get_recent_running_workouts(
        self, **_kwargs: Any
    ) -> list[dict[str, Any]]:  # pragma: no cover - guard
        raise AssertionError("PlanService must obtain running data from the context")

    def save_full_plan(self, payload: dict[str, Any]) -> int:
        self.saved = payload
        return 88


@pytest.mark.parametrize(
    ("service_method", "factory_method", "is_test"),
    [
        ("create_and_persist_531_block", "create_unified_531_block_plan", False),
        ("create_and_persist_strength_test_week", "create_strength_test_plan", True),
    ],
)
def test_plan_service_uses_injected_context_for_both_generation_routes(
    monkeypatch: pytest.MonkeyPatch,
    service_method: str,
    factory_method: str,
    is_test: bool,
) -> None:
    context = _test_context()
    assembler = StubAssembler(context)
    dal = PlanServiceDalGuard()
    service = PlanService(
        dal=dal,  # type: ignore[arg-type]
        context_assembler=assembler,
    )
    captured: dict[str, Any] = {}

    def build_plan(start_date: date, training_maxes: dict[str, float], **kwargs: Any):
        captured.update(
            {
                "start_date": start_date,
                "training_maxes": training_maxes,
                **kwargs,
            }
        )
        return {
            "start_date": start_date,
            "weeks": 1,
            "plan_weeks": [{"week_number": 1, "is_test": is_test, "workouts": []}],
        }

    monkeypatch.setattr(service.factory, factory_method, build_plan)

    assert getattr(service, service_method)(GENERATION_DATE) == 88
    assert assembler.calls == [GENERATION_DATE]
    if not is_test:
        assert captured.pop("profile_id") == 9
    assert captured == {
        "start_date": GENERATION_DATE,
        "training_maxes": TRAINING_MAXES,
        "running_goal": RunningGoal(target_race="10k"),
        "health_metrics": [{"date": date(2026, 9, 6)}],
        "recent_runs": [{"date": date(2026, 9, 5), "distance_km": 5.0}],
    }
    assert dal.saved is not None
    metadata = dal.saved["metadata"]["plan_generation_context"]
    assert metadata["sources"]["health"]["source"] == (
        "profile_scoped_health_observations"
    )
    assert metadata["scope"] == {
        "health_recovery": "profile_scoped_authorized_source_rows",
        "running_workouts": "profile_scoped_authorized_provider_rows",
        "wger_strength": "scoped_optional_not_wired_to_coordinator",
        "adherence": "scoped_external_volume_proxy",
        "exercise_difficulty": "scoped_reported_completion_or_episode_prescription",
    }


def test_container_injects_the_registered_context_assembler() -> None:
    assembler = StubAssembler(_test_context())
    dal = PlanServiceDalGuard()
    container = build_container(
        overrides={
            PostgresDal: dal,
            PlanGenerationContextAssembler: assembler,
        }
    )

    service = container.resolve(PlanService)

    assert service.context_assembler is assembler


def test_container_composes_postgres_running_goal_read_boundary() -> None:
    dal = SimpleNamespace(pool=object())
    container = build_container(overrides={PostgresDal: dal})

    repository = container.resolve(RunningGoalRepository)
    resolver = container.resolve(RunningGoalResolver)
    assembler = container.resolve(PlanGenerationContextAssembler)

    assert isinstance(repository, PostgresRunningGoalRepository)
    assert isinstance(resolver, RunningGoalResolver)
    assert isinstance(assembler, LegacyPlanGenerationContextAssembler)
    assert isinstance(assembler._running_goal_resolver, RunningGoalResolver)
