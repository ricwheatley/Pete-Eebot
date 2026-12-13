"""Read-only projection of snapshot v1. No profile or repository discovery."""

from dataclasses import dataclass
from datetime import timedelta
from math import isfinite

from pete_e.domain.plan_generation_context import LOAD_DAYS, PlanGenerationContext
from pete_e.domain.validation import assess_recovery_and_backoff


@dataclass(frozen=True)
class CoordinatorEvidence:
    readiness: float | None
    weekly_load: float | None
    strength_kg: float | None
    flags: tuple[str, ...]
    summary: dict


def _nonnegative(value):
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if isfinite(number) and number >= 0 else None


def normalized_score(row: dict) -> float | None:
    """Average available percentage scores, retaining measured zero."""
    scores = []
    for keys in (
        ("hrv_recovery_score", "hrv_score"),
        ("body_battery", "recovery_score"),
    ):
        for key in keys:
            value = _nonnegative(row.get(key))
            if value is not None and value <= 100:
                scores.append(value)
                break
    return sum(scores) / len(scores) / 100 if scores else None


def _readiness(rows, cutoff, status):
    if status != "available":
        return None, status
    # A direct score of zero is valid. HRV in milliseconds is not a score.
    for row in sorted(rows, key=lambda r: r["date"], reverse=True):
        if (cutoff - row["date"]).days >= 7:
            break
        score = normalized_score(row)
        if score is not None:
            return score, "score"
    # Production health rows carry raw metrics. Require an actual comparison
    # before interpreting the validation engine's default "none" severity.
    recovery = assess_recovery_and_backoff(rows, cutoff + timedelta(days=1))
    m = recovery.metrics
    if any(
        (m.get(f"avg_{metric}_7d") or 0) > 0 and (m.get(f"{metric}_baseline") or 0) > 0
        for metric in ("sleep", "rhr", "hrv")
    ):
        return {"none": 0.7, "mild": 0.5, "moderate": 0.3, "severe": 0.2}[
            recovery.severity
        ], "recovery_proxy"
    return None, "unsupported"


def project(snapshot: PlanGenerationContext) -> CoordinatorEvidence:
    end = snapshot.observation_cutoff
    start = end - timedelta(days=LOAD_DAYS - 1)
    p = snapshot.provenance

    def status(source):
        description = source.describe(end)
        return "stale" if description["freshness"] == "stale" else description["status"]

    health = snapshot.copy_health_observations()
    readiness, health_state = _readiness(
        health, end, status(p.recent_health_observations)
    )
    runs = [
        row
        for row in snapshot.recent_running_observations
        if start <= row.get("workout_date", row.get("date")) <= end
    ]
    run_state = status(p.recent_running_observations)
    minutes = None
    if run_state == "available":
        durations = [_nonnegative(row.get("duration_sec")) for row in runs]
        if durations and None not in durations:
            minutes = sum(durations) / 60
        else:
            run_state = "unsupported"
    strength = snapshot.strength
    kg = strength.workload_kg if strength.status == "available" else None
    # Never silently impute one missing modality as zero.
    load = (
        round((minutes + kg / 100) / 2, 1)
        if minutes is not None and kg is not None
        else None
    )
    flags = []
    if readiness is None or sum(row["date"] >= start for row in health) < 7:
        flags.append("limited_health_history")
    if minutes is None or len(runs) < 2:
        flags.append("limited_running_history")
    if kg is None or strength.group_count < 2:
        flags.append("limited_strength_history")
    return CoordinatorEvidence(
        readiness,
        load,
        kg,
        tuple(flags),
        {
            "snapshot_id": snapshot.snapshot_id,
            "observation_cutoff": end.isoformat(),
            "load_window_start": start.isoformat(),
            "readiness_status": health_state,
            "running_status": run_state,
            "run_minutes": minutes,
            "strength_status": strength.status,
            "external_volume_kg": kg,
            "load_status": "estimated" if load is not None else "unavailable",
            "adherence_status": "unavailable",
        },
    )
