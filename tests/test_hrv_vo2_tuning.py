from datetime import date, timedelta
from typing import Any, Dict, List

import pytest

from pete_e.domain.validation import assess_recovery_and_backoff


def _hrv_row(day: date, *, rhr: float = 50.0, sleep: float = 420.0, hrv: float = 60.0) -> Dict[str, Any]:
    return {
        "date": day,
        "hr_resting": rhr,
        "sleep_total_minutes": sleep,
        "hrv_sdnn_ms": hrv,
    }
    """Perform hrv row."""


@pytest.mark.parametrize("drop_percent, expected_severity", [(0.18, True), (0.30, True)])
def test_downward_hrv_trend_triggers_backoff(drop_percent: float, expected_severity: bool) -> None:
    reference = date(2025, 9, 22)
    week_start = reference + timedelta(days=1)

    baseline_value = 64.0
    drop_value = baseline_value * (1 - drop_percent)

    rows: List[Dict[str, Any]] = []
    for offset in range(40):
        day = reference - timedelta(days=offset)
        rows.append(_hrv_row(day, hrv=baseline_value))
    for offset in range(7):
        rows[offset]["hrv_sdnn_ms"] = drop_value

    rec = assess_recovery_and_backoff(rows, week_start)

    assert rec.needs_backoff is expected_severity
    assert any("hrv" in reason.lower() for reason in rec.reasons)
    assert "avg_hrv_7d" in rec.metrics
    assert rec.metrics["avg_hrv_7d"] == pytest.approx(drop_value)
    """Perform test downward hrv trend triggers backoff."""
