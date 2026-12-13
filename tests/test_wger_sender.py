from datetime import date
from unittest.mock import Mock

import pytest

from pete_e.application import wger_sender


@pytest.mark.parametrize("status", ["exported", "skipped"])
def test_sender_delegates_selection_readiness_and_export_to_owned_service(
    monkeypatch, status
):
    dal = object()
    service = Mock()
    service.export_plan_week.return_value = {"status": status}
    factory = Mock(return_value=service)
    monkeypatch.setattr(wger_sender, "WgerExportService", factory)
    assert wger_sender.push_week(dal, 10, 2, start_date=date(2026, 9, 7)) == {
        "status": status
    }
    factory.assert_called_once_with(dal)
    service.export_plan_week.assert_called_once_with(
        plan_id=10, week_number=2, start_date=date(2026, 9, 7), force_overwrite=True
    )


def test_sender_does_not_fallback_after_owned_export_failure(monkeypatch):
    service = Mock()
    service.export_plan_week.side_effect = RuntimeError("owned export unavailable")
    factory = Mock(return_value=service)
    monkeypatch.setattr(wger_sender, "WgerExportService", factory)
    with pytest.raises(RuntimeError, match="owned export unavailable"):
        wger_sender.push_week(object(), 10, start_date=date(2026, 9, 7))
    assert factory.call_count == service.export_plan_week.call_count == 1
