"""Running goals and observed training load."""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from datetime import date, datetime, timedelta
from typing import Any, Dict, Iterable, List


@dataclass(frozen=True)
class RunningGoal:
    """Profile-specific race goals for reporting."""

    target_race: str | None = None
    race_date: date | None = None
    target_time: str | None = None
    weight_loss_target_kg: float | None = None


@dataclass(frozen=True)
class RunningLoadSummary:
    """Recent run-specific training load derived from Apple workout rows."""

    runs_28d: int = 0
    runs_90d: int = 0
    avg_weekly_km_28d: float = 0.0
    avg_weekly_km_90d: float = 0.0
    longest_run_km_90d: float = 0.0
    last_7d_km: float = 0.0
    prior_21d_weekly_km: float = 0.0
    days_since_last_run: int | None = None


def _coerce_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return datetime.fromisoformat(text).date()
        except ValueError:
            try:
                return date.fromisoformat(text[:10])
            except ValueError:
                return None
    return None
    """Perform coerce date."""


def _coerce_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
    """Perform coerce float."""


def _normalise_runs(
    recent_runs: Iterable[Dict[str, Any]] | None,
) -> List[Dict[str, Any]]:
    normalised: List[Dict[str, Any]] = []
    for row in recent_runs or []:
        if not isinstance(row, dict):
            continue
        run_date = _coerce_date(
            row.get("workout_date") or row.get("start_time") or row.get("date")
        )
        distance = _coerce_float(row.get("total_distance_km") or row.get("distance_km"))
        if (
            run_date is None
            or distance is None
            or not isfinite(distance)
            or distance <= 0
        ):
            continue
        normalised.append(
            {
                "date": run_date,
                "distance_km": distance,
                "duration_sec": _coerce_float(row.get("duration_sec")),
                "avg_hr": _coerce_float(row.get("avg_hr")),
            }
        )
    normalised.sort(key=lambda item: item["date"])
    return normalised
    """Perform normalise runs."""


def summarise_running_load(
    recent_runs: Iterable[Dict[str, Any]] | None,
    *,
    as_of: date,
) -> RunningLoadSummary:
    """Summarise recent running volume without counting walking distance."""

    runs = [run for run in _normalise_runs(recent_runs) if run["date"] <= as_of]
    if not runs:
        return RunningLoadSummary()

    start_28 = as_of - timedelta(days=27)
    start_90 = as_of - timedelta(days=89)
    start_7 = as_of - timedelta(days=6)
    prior_21_start = as_of - timedelta(days=27)
    prior_21_end = as_of - timedelta(days=7)

    runs_28 = [run for run in runs if start_28 <= run["date"] <= as_of]
    runs_90 = [run for run in runs if start_90 <= run["date"] <= as_of]
    runs_7 = [run for run in runs if start_7 <= run["date"] <= as_of]
    prior_21 = [run for run in runs if prior_21_start <= run["date"] <= prior_21_end]

    total_28 = sum(run["distance_km"] for run in runs_28)
    total_90 = sum(run["distance_km"] for run in runs_90)
    last_7 = sum(run["distance_km"] for run in runs_7)
    prior_21_total = sum(run["distance_km"] for run in prior_21)
    last_run_date = max(run["date"] for run in runs)

    return RunningLoadSummary(
        runs_28d=len(runs_28),
        runs_90d=len(runs_90),
        avg_weekly_km_28d=total_28 / 4.0,
        avg_weekly_km_90d=total_90 / (90.0 / 7.0),
        longest_run_km_90d=max((run["distance_km"] for run in runs_90), default=0.0),
        last_7d_km=last_7,
        prior_21d_weekly_km=prior_21_total / 3.0,
        days_since_last_run=(as_of - last_run_date).days,
    )
