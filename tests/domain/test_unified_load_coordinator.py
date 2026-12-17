from __future__ import annotations

from datetime import date

from pete_e.domain.unified_load_coordinator import (
    ContextAssembler,
    StressBudgetEngine,
    UnifiedLoadCoordinator,
)


class StubDal:
    def __init__(self, readiness: float, sparse: bool = False) -> None:
        self._readiness = readiness
        self._sparse = sparse

    def get_latest_training_maxes(self):
        return {} if self._sparse else {"squat": 140.0, "bench": 100.0}

    def get_recent_running_workouts(self, *, days: int, end_date: date):
        if self._sparse:
            return []
        return [
            {"duration_sec": 2400, "total_distance_km": 5.0},
            {"duration_sec": 3600, "total_distance_km": 8.0},
        ]

    def get_historical_metrics(self, days: int):
        if self._sparse:
            return []
        score = self._readiness * 100.0
        return [{"hrv_recovery_score": score, "body_battery": score} for _ in range(14)]

    def get_recent_strength_workouts(self, *, days: int, end_date: date):
        if self._sparse:
            return []
        return [
            {"volume_kg": 5000.0},
            {"volume_kg": 4500.0},
        ]

    def get_recent_adherence_signal(self, *, days: int, end_date: date):
        return 0.9


def _compute_budget(readiness: float, sparse: bool = False):
    dal = StubDal(readiness=readiness, sparse=sparse)
    assembler = ContextAssembler(
        dal, health_source=dal, running_source=dal, strength_source=dal
    )
    coordinator = UnifiedLoadCoordinator(
        context_assembler=assembler, stress_budget_engine=StressBudgetEngine()
    )
    context = coordinator.assemble_context(
        plan_start_date=date(2026, 5, 4), week_number=1
    )
    budget = coordinator.compute_budget(context)
    return context, budget


def test_green_readiness_budget() -> None:
    _, budget = _compute_budget(0.8)
    assert budget.target > 70
    assert budget.maximum > budget.target > budget.minimum
    assert budget.confidence >= 0.8


def test_amber_readiness_budget() -> None:
    _, budget = _compute_budget(0.55)
    assert budget.target > 60
    assert budget.minimum < budget.target < budget.maximum


def test_red_readiness_budget() -> None:
    _, budget = _compute_budget(0.25)
    assert budget.target < 80
    assert budget.maximum < _compute_budget(0.8)[1].maximum


def test_sparse_data_mode_sets_flags_and_lower_confidence() -> None:
    context, budget = _compute_budget(0.5, sparse=True)
    assert context.insufficient_data_flags
    assert "missing_training_maxes" in context.insufficient_data_flags
    assert budget.insufficient_data_flags == context.insufficient_data_flags
    assert budget.confidence < 0.8


def test_context_does_not_read_global_strength_when_scoped_inputs_fail() -> None:
    class GlobalTrainingDal(StubDal):
        def get_historical_metrics(self, days: int):  # pragma: no cover - guard
            raise AssertionError("global planner health must not be queried")

    class FailingScopedHealth:
        def get_historical_metrics(self, days: int):
            raise OSError("scoped health unavailable")

    assembler = ContextAssembler(
        GlobalTrainingDal(readiness=0.8),
        health_source=FailingScopedHealth(),
        running_source=GlobalTrainingDal(readiness=0.8),
    )
    coordinator = UnifiedLoadCoordinator(
        context_assembler=assembler,
        stress_budget_engine=StressBudgetEngine(),
    )

    context = coordinator.assemble_context(
        plan_start_date=date(2026, 5, 4),
        week_number=1,
    )

    assert context.readiness_score is None
    assert context.historical_health_metrics == ()
    assert len(context.recent_running_workouts) == 2
    assert context.recent_strength_workload is None
    assert context.training_maxes == {}
    assert context.adherence_ratio is None
    assert context.training_data_scope == ("scoped_optional_health_running_strength")
    assert context.health_data_source == "profile_scoped_health_unavailable"
    assert context.running_data_source == (
        "profile_scoped_structured_running_observations"
    )
    assert coordinator.decision_trace[-1].payload == {
        "readiness_score": None,
        "historical_weekly_load": None,
        "load_fallback": True,
        "readiness_fallback": True,
        "insufficient_data_flags": [
            "missing_training_maxes",
            "limited_health_history",
            "limited_strength_history",
        ],
        "health_data_source": "profile_scoped_health_unavailable",
        "running_data_source": "profile_scoped_structured_running_observations",
        "training_data_scope": ("scoped_optional_health_running_strength"),
        "shared_catalogue_sources": ["exercise_catalogue"],
    }


def test_scoped_running_failure_never_queries_global_running_history() -> None:
    class GlobalDal(StubDal):
        def get_recent_running_workouts(self, *, days: int, end_date: date):
            raise AssertionError("global running history must not be queried")

    class FailingRunning:
        def get_recent_running_workouts(self, *, days: int, end_date: date):
            raise OSError("scoped running unavailable")

    dal = GlobalDal(readiness=0.8)
    context = ContextAssembler(
        dal,
        health_source=dal,
        running_source=FailingRunning(),
    ).assemble(plan_start_date=date(2026, 5, 4), week_number=1)

    assert context.recent_running_workouts == ()
    assert context.running_data_source == "profile_scoped_running_unavailable"
    assert "limited_running_history" in context.insufficient_data_flags
