import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from pete_e.application import sync
from pete_e.application.jefit_refresh import JefitRefresh


@pytest.mark.parametrize(
    "reply,failed",
    [
        (["empty", "refreshed", "up to date or scheduled"], []),
        (["rate limited", "skipped", "skipped"], ["JEFIT"]),
        (["partial", "unavailable", "deferred"], ["JEFIT routine"]),
        (["partial", "refreshed", "review required"], ["JEFIT history"]),
        (["private content", "skipped", "skipped"], ["JEFIT"]),
    ],
)
def test_combined_job_preserves_other_sources_and_reports_refresh(
    monkeypatch, reply, failed
):
    child = Mock(return_value=SimpleNamespace(stdout=json.dumps(reply).encode()))
    monkeypatch.setattr("pete_e.application.jefit_refresh.subprocess.run", child)
    refresh = JefitRefresh()
    refresh.prepare(
        SimpleNamespace(id="test", actor={"workout_phase": "jefit:2026-01-01"}),
        SimpleNamespace(id="job", ownership_token=1),
    )
    daily = Mock(
        return_value=(
            True,
            [],
            {"Withings": "ok", "Apple Health": "ok", "JEFIT": "current"},
        )
    )
    monkeypatch.setattr(
        sync, "_build_orchestrator", lambda: SimpleNamespace(run_daily_sync=daily)
    )
    result = sync.run_sync_with_retries(days=7, retries=3, jefit_refresh=refresh)
    assert result.success == (not failed)
    assert result.failed_sources == failed
    assert result.source_statuses["JEFIT"] != "current"
    assert (
        result.source_statuses["Withings"]
        == result.source_statuses["Apple Health"]
        == "ok"
    )
    assert "private content" not in result.summary_line(days=7)
    child.assert_called_once()
    daily.assert_called_once_with(days=7)


def test_unactivated_manual_job_does_not_send(monkeypatch):
    child = Mock()
    monkeypatch.setattr("pete_e.application.jefit_refresh.subprocess.run", child)
    refresh = JefitRefresh()
    refresh.prepare(SimpleNamespace(operation="jefit_sync", actor={}), None)
    result = refresh.standalone()
    assert not result.success and result.source_statuses == {
        "JEFIT": "activation required"
    }
    child.assert_not_called()
