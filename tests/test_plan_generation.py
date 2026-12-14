from __future__ import annotations

from contextlib import contextmanager
from datetime import date

from pete_e.application.plan_generation import PlanGenerationService


def test_plan_generation_service_holds_lock(monkeypatch) -> None:
    calls: list[tuple[str, object]] = []

    class StubDal:
        @contextmanager
        def hold_plan_generation_lock(self):
            calls.append(("lock_enter", None))
            try:
                yield
            finally:
                calls.append(("lock_exit", None))
            """Perform hold plan generation lock."""

        def close(self) -> None:
            calls.append(("close", None))
            """Perform close."""
        """Represent StubDal."""

    class StubPlanService:
        def __init__(self, dal):
            assert isinstance(dal, StubDal)
            """Initialize this object."""

        def create_next_plan_for_cycle(self, *, start_date: date) -> int:
            calls.append(("create", start_date))
            return 42
            """Perform create next plan for cycle."""
        """Represent StubPlanService."""

    monkeypatch.setattr("pete_e.application.plan_generation.PlanService", StubPlanService)

    service = PlanGenerationService(
        dal_factory=StubDal,
    )

    plan_id = service.run(start_date=date(2024, 5, 6), dry_run=True)

    assert plan_id == 42
    assert calls == [
        ("lock_enter", None),
        ("create", date(2024, 5, 6)),
        ("lock_exit", None),
        ("close", None),
    ]
    """Perform test plan generation service holds lock."""
