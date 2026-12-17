from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Dict, List

import pytest

from pete_e.domain.validation import (
    PlanContext,
    collect_adherence_snapshot,
    assess_plan_readiness,
)


def _make_history(
    week_start: date,
    *,
    recent_hr: float = 50.0,
    recent_sleep: float = 480.0,
    baseline_hr: float = 50.0,
    baseline_sleep: float = 480.0,
) -> List[Dict[str, Any]]:
    obs_end = week_start - timedelta(days=1)
    base_start = obs_end - timedelta(days=179)
    recent_start = obs_end - timedelta(days=6)

    rows: List[Dict[str, Any]] = []
    current = base_start
    while current <= obs_end:
        if current >= recent_start:
            hr = recent_hr
            sleep = recent_sleep
        else:
            hr = baseline_hr
            sleep = baseline_sleep
        rows.append({
            "date": current,
            "hr_resting": hr,
            "sleep_total_minutes": sleep,
        })
        current += timedelta(days=1)
    return rows
    """Perform make history."""


def _build_snapshot(
    *,
    plan_context: PlanContext,
    week_start: date,
    planned_by_week: Dict[int, List[Dict[str, Any]]],
    actual_by_week: Dict[int, List[Dict[str, Any]]],
) -> Dict[str, Any] | None:
    days_since_start = (week_start - plan_context.start_date).days
    if days_since_start <= 0:
        return None
    prev_week_number = days_since_start // 7
    if prev_week_number <= 0:
        return None

    prev_week_start = week_start - timedelta(days=7)
    prev_week_end = week_start - timedelta(days=1)
    planned_rows = planned_by_week.get(prev_week_number, [])
    actual_rows = actual_by_week.get(prev_week_number, [])

    return collect_adherence_snapshot(
        plan_context=plan_context,
        week_number=prev_week_number,
        week_start=prev_week_start,
        week_end=prev_week_end,
        planned_rows=planned_rows,
        actual_rows=actual_rows,
    )
    """Perform build snapshot."""


@pytest.fixture
def plan_start() -> date:
    return date(2025, 9, 1)
    """Perform plan start."""


def test_lower_volume_is_observed_without_reducing_targets(plan_start: date) -> None:
    planned = {
        2: [
            {"muscle_id": 101, "target_volume_kg": 120.0},
            {"muscle_id": 102, "target_volume_kg": 140.0},
        ]
    }
    actual = {
        2: [
            {"muscle_id": 101, "actual_volume_kg": 60.0},
            {"muscle_id": 102, "actual_volume_kg": 80.0},
        ]
    }
    week_start = plan_start + timedelta(days=14)

    history = _make_history(week_start)
    plan_context = PlanContext(plan_id=101, start_date=plan_start)
    snapshot = _build_snapshot(
        plan_context=plan_context,
        week_start=week_start,
        planned_by_week=planned,
        actual_by_week=actual,
    )

    decision = assess_plan_readiness(
        history,
        week_start,
        plan_context=plan_context,
        adherence_snapshot=snapshot,
    )

    assert not decision.should_apply and not decision.applied
    assert decision.needs_backoff is False
    comparison = decision.recommendation.metrics["adherence"]
    assert comparison["ratio"] == pytest.approx(140 / 260)
    assert "applied_direction" not in comparison


def test_higher_volume_never_increases_targets(plan_start: date) -> None:
    planned = {
        2: [
            {"muscle_id": 201, "target_volume_kg": 100.0},
            {"muscle_id": 202, "target_volume_kg": 80.0},
        ]
    }
    actual = {
        2: [
            {"muscle_id": 201, "actual_volume_kg": 130.0},
            {"muscle_id": 202, "actual_volume_kg": 95.0},
        ]
    }
    week_start = plan_start + timedelta(days=14)

    history = _make_history(week_start)
    plan_context = PlanContext(plan_id=202, start_date=plan_start)
    snapshot = _build_snapshot(
        plan_context=plan_context,
        week_start=week_start,
        planned_by_week=planned,
        actual_by_week=actual,
    )

    decision = assess_plan_readiness(
        history,
        week_start,
        plan_context=plan_context,
        adherence_snapshot=snapshot,
    )

    assert not decision.should_apply and not decision.applied
    assert decision.needs_backoff is False
    comparison = decision.recommendation.metrics["adherence"]
    assert comparison["ratio"] == pytest.approx(225 / 180)
    assert "applied_direction" not in comparison


def test_higher_volume_cannot_suppress_recovery_warning(plan_start: date) -> None:
    planned = {
        2: [
            {"muscle_id": 301, "target_volume_kg": 110.0},
            {"muscle_id": 302, "target_volume_kg": 90.0},
        ]
    }
    actual = {
        2: [
            {"muscle_id": 301, "actual_volume_kg": 130.0},
            {"muscle_id": 302, "actual_volume_kg": 110.0},
        ]
    }
    week_start = plan_start + timedelta(days=14)

    history = _make_history(
        week_start,
        recent_hr=55.0,
        baseline_hr=50.0,
    )
    plan_context = PlanContext(plan_id=303, start_date=plan_start)
    snapshot = _build_snapshot(
        plan_context=plan_context,
        week_start=week_start,
        planned_by_week=planned,
        actual_by_week=actual,
    )

    decision = assess_plan_readiness(
        history,
        week_start,
        plan_context=plan_context,
        adherence_snapshot=snapshot,
    )

    assert not decision.should_apply and not decision.applied
    assert decision.needs_backoff is True
    comparison = decision.recommendation.metrics["adherence"]
    assert comparison["ratio"] == pytest.approx(240 / 200)
    assert "applied_direction" not in comparison
