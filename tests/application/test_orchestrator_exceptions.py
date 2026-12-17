from __future__ import annotations

from datetime import date

import pytest

from pete_e.application.exceptions import ValidationError
from pete_e.application.orchestrator import Orchestrator
from tests.di_utils import build_stub_container


class StubDal:
    def __init__(self, *, active_plan: dict | None = None, should_fail: bool = False) -> None:
        self._active_plan = active_plan
        self._should_fail = should_fail
        """Initialize this object."""

    def get_active_plan(self):
        if self._should_fail:
            raise RuntimeError("database down")
        return self._active_plan or {"start_date": date(2024, 1, 1), "weeks": 4}
        """Perform get active plan."""

    def close(self) -> None:  # pragma: no cover - not used here
        pass
        """Perform close."""
    """Represent StubDal."""


class ExplodingValidationService:
    def validate_and_adjust_plan(self, week_start: date):
        raise ValueError("validation boom")
        """Perform validate and adjust plan."""
    """Represent ExplodingValidationService."""


def _make_orchestrator(**overrides) -> Orchestrator:
    container = build_stub_container(
        dal=overrides.get("dal", StubDal()),
    )
    return Orchestrator(
        container=container,
        validation_service=overrides.get("validation_service"),
    )
    """Perform make orchestrator."""


def test_run_weekly_calibration_raises_validation_error(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[str] = []
    monkeypatch.setattr(
        "pete_e.application.orchestrator.log_utils.error",
        lambda message, tag=None: captured.append(message),
    )

    orch = _make_orchestrator(validation_service=ExplodingValidationService())

    with pytest.raises(ValidationError) as excinfo:
        orch.run_weekly_calibration(reference_date=date(2024, 5, 1))

    assert "validation boom" in str(excinfo.value)
    assert captured and "validation boom" in captured[0]
    """Perform test run weekly calibration raises validation error."""
