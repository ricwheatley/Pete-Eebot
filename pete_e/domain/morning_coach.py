"""Session-aware coaching decisions for the morning report."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Iterable, Mapping, Sequence

from pete_e.domain import schedule_rules
from pete_e.domain.running_planner import summarise_running_load
from pete_e.domain.validation import (
    BackoffRecommendation,
    assess_recovery_and_backoff,
)
from pete_e.utils import converters


_SEVERITY_RANK = {"none": 0, "mild": 1, "moderate": 2, "severe": 3}


@dataclass(frozen=True)
class TrainingGuidance:
    """Read-only report evidence. The compatibility flag signals a safety caution."""

    message: str
    severity: str = "none"
    reasons: tuple[str, ...] = ()

    @property
    def should_adjust(self) -> bool:
        return self.severity != "none"


@dataclass(frozen=True)
class _PlanItem:
    name: str
    day_of_week: int
    exercise_id: int | None = None
    is_cardio: bool = False
    sets: int | None = None
    reps: int | None = None
    rir: float | None = None
    target_weight_kg: float | None = None
    details: Mapping[str, Any] | None = None


def morning_training_guidance(
    *,
    health_metrics: Sequence[dict[str, Any]] | None,
    recent_runs: Iterable[dict[str, Any]] | None,
    action_date: date,
    plan_rows: Iterable[Mapping[str, Any]] | None,
) -> TrainingGuidance | None:
    """Describe recorded sessions and flag risk without changing the programme."""
    items = _normalise_plan_items(plan_rows, default_day=action_date.isoweekday())
    if not items:
        return None
    recovery = _assess_recovery(health_metrics, action_date=action_date)
    reasons = list(recovery.reasons) if recovery and recovery.needs_backoff else []
    severity = _normalise_severity(recovery.severity if recovery else "none")
    if any(_is_run(item) for item in items):
        load = _assess_run_load(recent_runs, action_date=action_date)
        if load:
            severity = _max_severity(severity, load[0])
            reasons.extend(load[1])
    session = _session_summary(items)
    if severity != "none":
        evidence = _readiness_reason_sentence(reasons)
        caution = (
            "Prioritise recovery and avoid intense effort."
            if severity == "severe"
            else "Watch for fatigue and stop if your form deteriorates."
        )
        return TrainingGuidance(
            f"Readiness caution for {session} ({severity}). {evidence}. {caution}",
            severity,
            tuple(reasons),
        )
    targets = _target_summary([item for item in items if _is_strength(item)])
    description = f"Recorded session: {session}."
    return TrainingGuidance(
        f"{description} Recorded targets: {targets}." if targets else description
    )


def _normalise_plan_items(
    rows: Iterable[Mapping[str, Any]] | None,
    *,
    default_day: int,
) -> list[_PlanItem]:
    items: list[_PlanItem] = []
    for row in rows or []:
        if not isinstance(row, Mapping):
            continue
        details = row.get("details")
        details_map = details if isinstance(details, Mapping) else None
        display_name = (
            _clean_text(details_map.get("display_name") if details_map else None)
            or _clean_text(row.get("exercise_name"))
            or _clean_text(row.get("comment"))
            or "Planned session"
        )
        exercise_id = _to_int(row.get("exercise_id") or row.get("exercise"))
        items.append(
            _PlanItem(
                name=display_name,
                day_of_week=_to_int(row.get("day_of_week")) or default_day,
                exercise_id=exercise_id,
                is_cardio=bool(row.get("is_cardio")),
                sets=_to_int(row.get("sets")),
                reps=_to_int(row.get("reps")),
                rir=converters.to_float(row.get("rir")),
                target_weight_kg=converters.to_float(row.get("target_weight_kg")),
                details=details_map,
            )
        )
    return items


def _assess_recovery(
    health_metrics: Sequence[dict[str, Any]] | None,
    *,
    action_date: date,
) -> BackoffRecommendation | None:
    rows = list(health_metrics or [])
    if not rows:
        return None
    try:
        return assess_recovery_and_backoff(rows, action_date)
    except Exception:
        return None


def _assess_run_load(
    recent_runs: Iterable[dict[str, Any]] | None,
    *,
    action_date: date,
) -> tuple[str, tuple[str, ...]] | None:
    load = summarise_running_load(recent_runs, as_of=action_date - timedelta(days=1))
    if load.prior_21d_weekly_km <= 0:
        return None
    jump_ratio = load.last_7d_km / load.prior_21d_weekly_km
    if load.last_7d_km >= 8.0 and jump_ratio >= 1.50:
        return (
            "mild",
            (
                f"run load jumped to {load.last_7d_km:.1f} km in 7 days "
                f"vs {load.prior_21d_weekly_km:.1f} km/week baseline",
            ),
        )
    return None


def _is_run(item: _PlanItem) -> bool:
    session_type = _session_type(item)
    if session_type in schedule_rules.RUN_SESSION_TYPES:
        return True
    if item.exercise_id in {
        schedule_rules.TREADMILL_RUN_ID,
        schedule_rules.OUTDOOR_RUN_ID,
    }:
        return True
    lowered = item.name.lower()
    return any(
        token in lowered for token in ("run", "jog", "interval", "tempo", "fartlek")
    )


def _is_strength(item: _PlanItem) -> bool:
    if _is_run(item):
        return False
    if item.is_cardio:
        return False
    if _session_type(item) == schedule_rules.STRETCH_SESSION_TYPE:
        return False
    return (
        item.exercise_id is not None
        or item.sets is not None
        or item.reps is not None
        or item.target_weight_kg is not None
    )


def _session_type(item: _PlanItem) -> str:
    details = item.details if isinstance(item.details, Mapping) else {}
    return str(details.get("session_type") or "").strip().lower()


def _session_summary(items: Sequence[_PlanItem]) -> str:
    names: list[str] = []
    for item in items:
        if item.name not in names:
            names.append(item.name)
        if len(names) == 3:
            break
    if not names:
        return "Rest"
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return f"{names[0]} & {names[1]}"
    return f"{names[0]}, {names[1]} + more"


def _target_summary(items: Sequence[_PlanItem]) -> str | None:
    from pete_e.domain.rest_policy import rest_label

    targets = []
    for item in items:
        rest = rest_label(item.details)
        if item.details and "performance" in item.details:
            from pete_e.domain.performance_display import description

            target = description(item.details, item.sets, item.reps)
            if item.target_weight_kg:
                target += " " + _format_weight(item.target_weight_kg)
            targets.append(f"{item.name} {target} {rest}".rstrip())
        elif item.target_weight_kg is not None:
            targets.append(
                f"{item.name} {_format_weight(item.target_weight_kg)} {rest}".rstrip()
            )
        elif rest:
            targets.append(f"{item.name} {rest}")
    return "; ".join(targets[:3]) or None


def _readiness_reason_sentence(reasons: Sequence[str]) -> str:
    cleaned = [
        reason.strip().rstrip(".") for reason in reasons if reason and reason.strip()
    ]
    if not cleaned:
        return ""
    if len(cleaned) == 1:
        return cleaned[0]
    return f"{cleaned[0]} and {cleaned[1]}"


def _format_weight(weight_kg: float | None) -> str:
    if weight_kg is None:
        return "bodyweight"
    rounded = round(float(weight_kg), 2)
    if rounded.is_integer():
        return f"{int(rounded)} kg"
    return f"{rounded:.2f}".rstrip("0").rstrip(".") + " kg"


def _max_severity(left: str, right: str) -> str:
    left = _normalise_severity(left)
    right = _normalise_severity(right)
    return left if _SEVERITY_RANK[left] >= _SEVERITY_RANK[right] else right


def _normalise_severity(value: str | None) -> str:
    severity = str(value or "none").strip().lower()
    return severity if severity in _SEVERITY_RANK else "none"


def _to_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return None


def _clean_text(value: Any) -> str | None:
    text = str(value or "").strip()
    return text or None
