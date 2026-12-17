"""Additional unit coverage for observed recovery."""

from __future__ import annotations


from pete_e.domain.entities import compute_recovery_flag
from pete_e.config import settings


def _make_metrics(rhr: float | None, sleep: float | None, count: int):
    return [{"hr_resting": rhr, "sleep_asleep_minutes": sleep} for _ in range(count)]
    """Perform make metrics."""


def test_compute_recovery_flag_defaults_to_true_with_missing_data():
    assert compute_recovery_flag([], []) is True
    metrics = _make_metrics(None, 400, 7)
    baseline = _make_metrics(50, 400, settings.BASELINE_DAYS)
    assert compute_recovery_flag(metrics, baseline) is True
    """Perform test compute recovery flag defaults to true with missing data."""


def test_compute_recovery_flag_detects_poor_recovery():
    metrics = _make_metrics(60, 300, 7)
    baseline = _make_metrics(50, 420, settings.BASELINE_DAYS)
    assert compute_recovery_flag(metrics, baseline) is False
    """Perform test compute recovery flag detects poor recovery."""
