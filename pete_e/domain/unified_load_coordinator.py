"""Read-only training load, evidence quality and safety bounds."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from enum import Enum
from typing import Any, Dict, List, Optional, Sequence

from pete_e.domain import logging as log_utils
from pete_e.domain.coordinator_evidence import CoordinatorEvidence, normalized_score


class PlanDecisionReasonCode(str, Enum):
    """Structured reason codes for planner trace events."""

    CONTEXT_ASSEMBLED = "context_assembled"
    BUDGET_COMPUTED = "budget_computed"


@dataclass(frozen=True)
class WeeklyStressBudget:
    """Per-week training load target and bounds."""

    target: float
    minimum: float
    maximum: float
    confidence: float = 0.0
    insufficient_data_flags: tuple[str, ...] = ()


@dataclass(frozen=True)
class GlobalTrainingContext:
    """Weekly decision inputs. Missing evidence stays nullable until budgeting."""

    plan_start_date: date
    week_number: int
    readiness_score: float | None
    historical_weekly_load: float | None
    training_maxes: Dict[str, Optional[float]] = field(default_factory=dict)
    recent_running_workouts: tuple[Dict[str, Any], ...] = ()
    historical_health_metrics: tuple[Dict[str, Any], ...] = ()
    recent_strength_workload: Optional[float] = None
    adherence_ratio: Optional[float] = None
    insufficient_data_flags: tuple[str, ...] = ()
    health_data_source: str = "profile_scoped_health_unavailable"
    running_data_source: str = "profile_scoped_running_unavailable"
    training_data_scope: str = "scoped_optional_health_running_strength"

    @property
    def budget_readiness(self) -> float:
        return self.readiness_score if self.readiness_score is not None else 0.5


class ContextAssembler:
    """Collect separately supplied scoped inputs, with no unrestricted DAL fallback."""

    def __init__(
        self,
        dal: Any,
        *,
        health_source: Any | None = None,
        running_source: Any | None = None,
        strength_source: Any | None = None,
    ) -> None:
        self._dal = dal
        self._health_source = health_source
        self._running_source = running_source
        self._strength_source = strength_source

    def assemble(self, *, plan_start_date: date, week_number: int) -> GlobalTrainingContext:
        flags: list[str] = []
        training_maxes = self._safe_call("get_latest_training_maxes", default={})
        running, running_data_source = self._load_profile_scoped_running(
            plan_start_date - timedelta(days=1)
        )
        health, health_data_source = self._load_profile_scoped_health()
        strength = self._safe_call(
            "get_recent_strength_workouts",
            default=[],
            kwargs={"days": 14, "end_date": plan_start_date - timedelta(days=1)},
        )
        adherence = self._safe_call(
            "get_recent_adherence_signal",
            default=None,
            kwargs={"days": 21, "end_date": plan_start_date - timedelta(days=1)},
        )
        readiness_score = normalized_score(health[-1]) if health else None
        historical_weekly_load = self._estimate_historical_weekly_load(running, strength)
        strength_workload = (
            self._estimate_strength_workload(strength) if strength else None
        )
        if not training_maxes:
            flags.append("missing_training_maxes")
        if len(running) < 2:
            flags.append("limited_running_history")
        if readiness_score is None or len(health) < 7:
            flags.append("limited_health_history")
        if strength_workload is None or len(strength) < 2:
            flags.append("limited_strength_history")
        return GlobalTrainingContext(
            plan_start_date=plan_start_date,
            week_number=week_number,
            readiness_score=readiness_score,
            historical_weekly_load=historical_weekly_load,
            training_maxes=training_maxes,
            recent_running_workouts=tuple(running),
            historical_health_metrics=tuple(health),
            recent_strength_workload=strength_workload,
            adherence_ratio=adherence,
            insufficient_data_flags=tuple(flags),
            health_data_source=health_data_source,
            running_data_source=running_data_source,
        )

    def _load_profile_scoped_health(self) -> tuple[List[Dict[str, Any]], str]:
        """Load optional health without consulting the global training DAL."""

        loader = getattr(self._health_source, "get_historical_metrics", None)
        if not callable(loader):
            return [], "profile_scoped_health_unavailable"
        try:
            return list(loader(21) or []), "profile_scoped_health_sources"
        except Exception:
            return [], "profile_scoped_health_unavailable"

    def _load_profile_scoped_running(
        self,
        end_date: date,
    ) -> tuple[List[Dict[str, Any]], str]:
        """Load optional running without consulting the global training DAL."""

        loader = getattr(
            self._running_source,
            "get_recent_running_workouts",
            None,
        )
        if not callable(loader):
            return [], "profile_scoped_running_unavailable"
        try:
            return (
                list(loader(days=14, end_date=end_date) or []),
                "profile_scoped_structured_running_observations",
            )
        except Exception:
            return [], "profile_scoped_running_unavailable"

    def _safe_call(self, fn_name: str, *, default: Any, args: tuple[Any, ...] = (), kwargs: Optional[dict[str, Any]] = None) -> Any:
        fn = getattr(self._strength_source, fn_name, None)
        if not callable(fn):
            return default
        try:
            return fn(*args, **(kwargs or {}))
        except Exception:
            return default

    def _estimate_historical_weekly_load(self, running, strength):
        kg = self._estimate_strength_workload(strength)
        if kg is None or not running or any(w.get("duration_sec") is None for w in running):
            return None
        return round((sum(float(w["duration_sec"]) for w in running) / 60 + kg / 100) / 2, 1)

    def _estimate_strength_workload(self, strength: List[Dict[str, Any]]) -> float | None:
        if not strength or any(w.get("volume_kg") is None for w in strength):
            return None
        return round(sum(float(w["volume_kg"]) for w in strength), 1)


class StressBudgetEngine:
    """Calculate aggregate load bounds from readiness and historical workload."""

    def compute(self, context: GlobalTrainingContext) -> WeeklyStressBudget:
        readiness = context.budget_readiness
        base = max(40.0, context.historical_weekly_load if context.historical_weekly_load is not None else 80.0)
        if readiness >= 0.7:
            total = base * 1.1
        elif readiness >= 0.4:
            total = base * 0.95
        else:
            total = base * 0.75
        flag_count = len(context.insufficient_data_flags)
        confidence = max(0.2, min(1.0, 0.95 - (0.15 * flag_count)))
        return WeeklyStressBudget(
            target=round(total, 1),
            minimum=round(total * 0.85, 1),
            maximum=round(total * 1.15, 1),
            confidence=round(confidence, 2),
            insufficient_data_flags=context.insufficient_data_flags,
        )


@dataclass(frozen=True)
class PlanDecisionTrace:
    """Serializable, structured trace message for planner decisions."""

    week_number: int
    stage: str
    reason_code: PlanDecisionReasonCode
    detail: str
    payload: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["reason_code"] = self.reason_code.value
        return data


class UnifiedLoadCoordinator:
    """Read-only load assessment and trace of its evidence and safety bounds."""

    def __init__(
        self,
        *,
        context_assembler: Optional[ContextAssembler] = None,
        stress_budget_engine: Optional[StressBudgetEngine] = None,
    ) -> None:
        self._decision_trace: List[PlanDecisionTrace] = []
        self._context_assembler = context_assembler
        self._stress_budget_engine = stress_budget_engine or StressBudgetEngine()

    @property
    def decision_trace(self) -> Sequence[PlanDecisionTrace]:
        return tuple(self._decision_trace)

    def assemble_context(
        self, *, plan_start_date: date, week_number: int,
        evidence: CoordinatorEvidence | None = None,
    ) -> GlobalTrainingContext:
        if evidence is None and self._context_assembler:
            context = self._context_assembler.assemble(
                plan_start_date=plan_start_date, week_number=week_number
            )
        else:
            context = GlobalTrainingContext(
                plan_start_date=plan_start_date,
                week_number=week_number,
                readiness_score=evidence.readiness if evidence else None,
                historical_weekly_load=evidence.weekly_load if evidence else None,
                recent_strength_workload=evidence.strength_kg if evidence else None,
                insufficient_data_flags=evidence.flags if evidence else ("missing_snapshot",),
                health_data_source="snapshot_v1" if evidence else "unavailable",
                running_data_source="snapshot_v1" if evidence else "unavailable",
            )
        self._emit_trace(
            PlanDecisionTrace(
                week_number=week_number,
                stage="assemble_context",
                reason_code=PlanDecisionReasonCode.CONTEXT_ASSEMBLED,
                detail="Observed weekly load inputs.",
                payload={
                    **(evidence.summary if evidence else {}),
                    "readiness_score": context.readiness_score,
                    "historical_weekly_load": context.historical_weekly_load,
                    "readiness_fallback": context.readiness_score is None,
                    "load_fallback": context.historical_weekly_load is None,
                    "insufficient_data_flags": list(context.insufficient_data_flags),
                    "health_data_source": context.health_data_source,
                    "running_data_source": context.running_data_source,
                    "training_data_scope": context.training_data_scope,
                    "shared_catalogue_sources": ["exercise_catalogue"],
                },
            )
        )
        return context

    def compute_budget(self, context: GlobalTrainingContext) -> WeeklyStressBudget:
        """Compute initial stress budget from the global context."""

        budget = self._stress_budget_engine.compute(context)
        self._emit_trace(
            PlanDecisionTrace(
                week_number=context.week_number,
                stage="compute_budget",
                reason_code=PlanDecisionReasonCode.BUDGET_COMPUTED,
                detail="Computed weekly stress budget.",
                payload=asdict(budget),
            )
        )
        return budget

    def _emit_trace(self, trace: PlanDecisionTrace) -> None:
        self._decision_trace.append(trace)
        log_utils.info(f"plan_decision_trace week={trace.week_number} stage={trace.stage}")
