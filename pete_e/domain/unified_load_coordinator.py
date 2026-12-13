"""Unified planner domain primitives + Phase 1 context/budget engines."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from enum import Enum
from typing import Any, Dict, List, Optional, Sequence

from pete_e.domain import logging as log_utils
from pete_e.domain.coordinator_evidence import CoordinatorEvidence, normalized_score
from pete_e.domain.planner_flags import PlannerFeatureFlags


class PlanDecisionReasonCode(str, Enum):
    """Structured reason codes for planner trace events."""

    CONTEXT_ASSEMBLED = "context_assembled"
    BUDGET_COMPUTED = "budget_computed"
    CANDIDATE_GENERATED = "candidate_generated"
    CANDIDATE_REJECTED = "candidate_rejected"
    CONSTRAINT_APPLIED = "constraint_applied"
    FEATURE_FLAG_APPLIED = "feature_flag_applied"
    WEEK_FINALIZED = "week_finalized"


@dataclass(frozen=True)
class WeeklyStressBudget:
    """Per-week training load target and bounds."""

    target: float
    minimum: float
    maximum: float
    run_target: float = 0.0
    strength_target: float = 0.0
    confidence: float = 0.0
    insufficient_data_flags: tuple[str, ...] = ()


@dataclass(frozen=True)
class SessionConstraintSet:
    """Hard and soft constraints used when filtering candidate sessions."""

    max_sessions: int
    min_recovery_days: int
    disallowed_days: tuple[int, ...] = ()


@dataclass(frozen=True)
class GlobalTrainingContext:
    """Weekly decision inputs. Missing evidence stays nullable until budgeting."""

    plan_start_date: date
    week_number: int
    readiness_score: float | None
    historical_weekly_load: float | None
    constraints: SessionConstraintSet
    goal_phase: str = "build"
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

    def assemble(self, *, plan_start_date: date, week_number: int, goal_phase: str = "build") -> GlobalTrainingContext:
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
            constraints=SessionConstraintSet(max_sessions=5, min_recovery_days=1),
            goal_phase=goal_phase,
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
    """Allocate weekly stress budget by readiness and phase."""

    def compute(self, context: GlobalTrainingContext) -> WeeklyStressBudget:
        readiness = context.budget_readiness
        base = max(40.0, context.historical_weekly_load if context.historical_weekly_load is not None else 80.0)
        if readiness >= 0.7:
            total = base * 1.1
        elif readiness >= 0.4:
            total = base * 0.95
        else:
            total = base * 0.75
        phase_split = {"build": 0.55, "peak": 0.65, "deload": 0.45}.get(context.goal_phase, 0.55)
        if readiness < 0.4:
            phase_split = min(phase_split, 0.50)
        run_target = total * phase_split
        strength_target = total - run_target
        flag_count = len(context.insufficient_data_flags)
        confidence = max(0.2, min(1.0, 0.95 - (0.15 * flag_count)))
        return WeeklyStressBudget(
            target=round(total, 1),
            minimum=round(total * 0.85, 1),
            maximum=round(total * 1.15, 1),
            run_target=round(run_target, 1),
            strength_target=round(strength_target, 1),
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
    """Unified planner load coordinator with deterministic constraint execution."""

    def __init__(
        self,
        *,
        context_assembler: Optional[ContextAssembler] = None,
        stress_budget_engine: Optional[StressBudgetEngine] = None,
        feature_flags: PlannerFeatureFlags | None = None,
    ) -> None:
        self._decision_trace: List[PlanDecisionTrace] = []
        self._context_assembler = context_assembler
        self._stress_budget_engine = stress_budget_engine or StressBudgetEngine()
        self._feature_flags = feature_flags or PlannerFeatureFlags()

    @property
    def decision_trace(self) -> Sequence[PlanDecisionTrace]:
        return tuple(self._decision_trace)

    def week_trace(self, week_number: int, changes: list[dict]) -> list[dict]:
        """Attach effective changes only after the factory has materialized the rows."""
        trace = []
        for item in self.decision_trace:
            if item.week_number != week_number:
                continue
            event = item.to_dict()
            if item.reason_code == PlanDecisionReasonCode.WEEK_FINALIZED:
                event["payload"]["prescription_changes"] = changes
            trace.append(event)
        return trace

    def assemble_context(
        self, *, plan_start_date: date, week_number: int, goal_phase: str = "build",
        evidence: CoordinatorEvidence | None = None,
    ) -> GlobalTrainingContext:
        if evidence is None and self._context_assembler:
            context = self._context_assembler.assemble(
                plan_start_date=plan_start_date, week_number=week_number, goal_phase=goal_phase
            )
        else:
            context = GlobalTrainingContext(
                plan_start_date=plan_start_date,
                week_number=week_number,
                goal_phase=goal_phase,
                readiness_score=evidence.readiness if evidence else None,
                historical_weekly_load=evidence.weekly_load if evidence else None,
                recent_strength_workload=evidence.strength_kg if evidence else None,
                insufficient_data_flags=evidence.flags if evidence else ("missing_snapshot",),
                health_data_source="snapshot_v1" if evidence else "unavailable",
                running_data_source="snapshot_v1" if evidence else "unavailable",
                constraints=SessionConstraintSet(max_sessions=9, min_recovery_days=1),
            )
        self._emit_trace(
            PlanDecisionTrace(
                week_number=week_number,
                stage="assemble_context",
                reason_code=PlanDecisionReasonCode.CONTEXT_ASSEMBLED,
                detail="Selected weekly planning inputs.",
                payload={
                    **(evidence.summary if evidence else {}),
                    "goal_phase": goal_phase,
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

    def generate_candidates(
        self,
        context: GlobalTrainingContext,
        budget: WeeklyStressBudget,
        *,
        strength_candidates: Sequence[Dict[str, Any]] | None = None,
        run_candidates: Sequence[Dict[str, Any]] | None = None,
    ) -> List[Dict[str, Any]]:
        """Generate integrated modality candidates prior to constraint filtering."""

        candidates: List[Dict[str, Any]] = [dict(item) for item in (strength_candidates or [])]
        candidates.extend(dict(item) for item in (run_candidates or []))
        self._emit_trace(
            PlanDecisionTrace(
                week_number=context.week_number,
                stage="generate_candidates",
                reason_code=PlanDecisionReasonCode.CANDIDATE_GENERATED,
                detail="Generated integrated run + strength candidate set.",
                payload={
                    "candidate_count": len(candidates),
                    "strength_count": len(strength_candidates or ()),
                    "run_count": len(run_candidates or ()),
                    "budget_target": budget.target,
                },
            )
        )
        return candidates

    def apply_constraints(
        self,
        context: GlobalTrainingContext,
        candidates: Sequence[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """Apply constraints to candidate sessions and return feasible sessions."""

        feasible = [dict(candidate) for candidate in candidates]
        ordered_constraints = (
            self._apply_long_run_vs_lower_strength_volume,
            self._apply_heavy_strength_vs_run_quality,
            self._apply_bilateral_recovery_backoff,
        )
        for fn in ordered_constraints:
            feasible = fn(context, feasible)
        if self._feature_flags.experimental_relaxed_session_spacing:
            affected = self._hard_session_spacing_drop_count(feasible)
            if affected:
                self._emit_trace(PlanDecisionTrace(
                    week_number=context.week_number,
                    stage="feature_flag_experimental_relaxed_session_spacing",
                    reason_code=PlanDecisionReasonCode.FEATURE_FLAG_APPLIED,
                    detail="Experimental relaxed spacing kept quality runs near heavy lower-body strength.",
                    payload={
                        "flag": "experimental_relaxed_session_spacing",
                        "affected_sessions": affected,
                    },
                ))
        else:
            feasible = self._apply_hard_session_spacing(context, feasible)
        self._emit_trace(
            PlanDecisionTrace(
                week_number=context.week_number,
                stage="apply_constraints",
                reason_code=PlanDecisionReasonCode.CONSTRAINT_APPLIED,
                detail="Applied unified weekly constraints in deterministic order.",
                payload={"input_count": len(candidates), "feasible_count": len(feasible)},
            )
        )
        return feasible

    def _apply_long_run_vs_lower_strength_volume(self, context: GlobalTrainingContext, sessions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        long_run = next((s for s in sessions if s.get("session_type") == "long_run"), None)
        lower_body_lifts = {"squat", "deadlift", "front_squat", "romanian_deadlift", "rdl", "lunge", "split_squat", "leg_press"}
        lower_strength = [
            s
            for s in sessions
            if s.get("session_type") == "strength"
            and (
                s.get("lower_body") is True
                or str(s.get("lift", "")).strip().lower() in lower_body_lifts
            )
        ]
        if not long_run or not lower_strength:
            return sessions
        if float(long_run.get("stress", 0.0)) < 8.0:
            return sessions
        adjusted = 0
        for session in lower_strength:
            volume = int(session.get("volume_sets", 0))
            if volume > 4:
                session["volume_sets"] = 4
                if "workouts" in session:
                    session["stress"] -= (volume - 4) * 1.2
                adjusted += 1
        if adjusted:
            self._emit_trace(PlanDecisionTrace(
                week_number=context.week_number,
                stage="constraint_long_run_lower_strength",
                reason_code=PlanDecisionReasonCode.CONSTRAINT_APPLIED,
                detail="Capped lower-day assistance candidates at four sets.",
                payload={"adjusted_sessions": adjusted},
            ))
        return sessions

    def _apply_heavy_strength_vs_run_quality(self, context: GlobalTrainingContext, sessions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        heavy_week = any(s.get("session_type") == "strength" and s.get("intensity_tag") == "heavy_top_set" for s in sessions)
        if not heavy_week:
            return sessions
        adjusted = 0
        for session in sessions:
            if session.get("session_type") == "run" and session.get("quality") == "high":
                session["quality"] = "moderate"
                session["stress"] = max(0.0, float(session.get("stress", 0.0)) - 2.0)
                adjusted += 1
        if adjusted:
            self._emit_trace(PlanDecisionTrace(
                week_number=context.week_number,
                stage="constraint_heavy_strength_run_quality",
                reason_code=PlanDecisionReasonCode.CONSTRAINT_APPLIED,
                detail="Selected steady running for high-intensity candidates.",
                payload={"adjusted_sessions": adjusted},
            ))
        return sessions

    def _apply_bilateral_recovery_backoff(self, context: GlobalTrainingContext, sessions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        if context.readiness_score is None or context.readiness_score >= 0.7:
            return sessions
        state = "amber" if context.readiness_score >= 0.4 else "red"
        strength_adj = 0
        run_adj = 0
        for session in sessions:
            if session.get("session_type") == "strength":
                session["stress"] = round(float(session.get("stress", 0.0)) * 0.85, 2)
                strength_adj += 1
            if session.get("session_type") in {"run", "long_run"}:
                session["stress"] = round(float(session.get("stress", 0.0)) * 0.85, 2)
                run_adj += 1
        if strength_adj or run_adj:
            self._emit_trace(PlanDecisionTrace(
                week_number=context.week_number,
                stage="constraint_bilateral_recovery_backoff",
                reason_code=PlanDecisionReasonCode.CONSTRAINT_APPLIED,
                detail="Scaled estimated stress only. Prescriptions unchanged.",
                payload={"readiness_state": state, "strength_adjusted": strength_adj, "run_adjusted": run_adj},
            ))
        return sessions

    def _apply_hard_session_spacing(self, context: GlobalTrainingContext, sessions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        heavy_days = {
            int(s.get("day_of_week"))
            for s in sessions
            if s.get("session_type") == "strength" and s.get("lift") in {"squat", "deadlift"} and s.get("intensity_tag") == "heavy_top_set"
        }
        if not heavy_days:
            return sessions
        dropped = 0
        kept: List[Dict[str, Any]] = []
        for session in sessions:
            if self._violates_hard_session_spacing(session, heavy_days):
                run_day = int(session.get("day_of_week"))
                if any(abs(run_day - heavy_day) <= 1 for heavy_day in heavy_days):
                    dropped += 1
                    continue
            kept.append(session)
        if dropped:
            self._emit_trace(PlanDecisionTrace(
                week_number=context.week_number,
                stage="constraint_hard_session_spacing",
                reason_code=PlanDecisionReasonCode.CONSTRAINT_APPLIED,
                detail="Removed high-intensity run within 24h of heavy squat/deadlift.",
                payload={"removed_sessions": dropped},
            ))
        return kept

    def _hard_session_spacing_drop_count(self, sessions: Sequence[Dict[str, Any]]) -> int:
        heavy_days = {
            int(s.get("day_of_week"))
            for s in sessions
            if s.get("session_type") == "strength" and s.get("lift") in {"squat", "deadlift"} and s.get("intensity_tag") == "heavy_top_set"
        }
        if not heavy_days:
            return 0
        affected = 0
        for session in sessions:
            if self._violates_hard_session_spacing(session, heavy_days):
                run_day = int(session.get("day_of_week"))
                if any(abs(run_day - heavy_day) <= 1 for heavy_day in heavy_days):
                    affected += 1
        return affected

    @staticmethod
    def _violates_hard_session_spacing(session: Dict[str, Any], heavy_days: set[int]) -> bool:
        if not heavy_days or session.get("required"):
            return False
        if session.get("session_type") != "run":
            return False
        if session.get("quality") not in {"high", "moderate"}:
            return False
        if float(session.get("stress", 0.0)) < 5.0:
            return False
        return not session.get("override_spacing")

    def finalize_week(
        self,
        context: GlobalTrainingContext,
        feasible_sessions: Sequence[Dict[str, Any]],
        budget: WeeklyStressBudget,
    ) -> List[Dict[str, Any]]:
        """Finalize integrated week output with session count + stress cap trimming."""

        max_sessions = max(1, int(context.constraints.max_sessions))
        prioritized = sorted(
            (dict(item) for item in feasible_sessions),
            key=lambda s: (bool(s.get("optional")), -float(s.get("stress", 0.0))),
        )
        running_total = 0.0
        finalized: List[Dict[str, Any]] = []
        for session in prioritized:
            stress = float(session.get("stress", 0.0))
            if session.get("optional") and (
                len(finalized) >= max_sessions or running_total + stress > budget.maximum
            ):
                continue
            running_total += stress
            finalized.append(session)
        finalized.sort(key=lambda s: (int(s.get("day_of_week", 0)), str(s.get("session_type", ""))))
        self._emit_trace(
            PlanDecisionTrace(
                week_number=context.week_number,
                stage="finalize_week",
                reason_code=PlanDecisionReasonCode.WEEK_FINALIZED,
                detail="Finalized integrated week output.",
                payload={"session_count": len(finalized), "stress_total": round(running_total, 2), "stress_cap": budget.maximum},
            )
        )
        return finalized

    def _emit_trace(self, trace: PlanDecisionTrace) -> None:
        self._decision_trace.append(trace)
        log_utils.info(f"plan_decision_trace week={trace.week_number} stage={trace.stage}")
