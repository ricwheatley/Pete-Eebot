from datetime import date, timedelta
from typing import Any, Dict, Optional

import pytest

from pete_e.application.exceptions import DataAccessError
from pete_e.application.plan_context_service import ApplicationPlanService
from pete_e.domain.validation import PlanContext


class StubDal:
    def __init__(
        self,
        *,
        active_plan: Optional[Dict[str, Any]] = None,
        fallback_plan: Optional[Dict[str, Any]] = None,
        active_raises: bool = False,
        fallback_raises: bool = False,
    ) -> None:
        self._active_plan = active_plan
        self._fallback_plan = fallback_plan
        self._active_raises = active_raises
        self._fallback_raises = fallback_raises
        self.requested_start: Optional[date] = None
        self.requested_profile: Optional[int] = None
        """Initialize this object."""

    def get_active_plan(self) -> Optional[Dict[str, Any]]:
        if self._active_raises:
            raise RuntimeError("boom")
        return self._active_plan
        """Perform get active plan."""

    def find_plan_by_start_date(self, start_date: date) -> Optional[Dict[str, Any]]:
        self.requested_start = start_date
        if self._fallback_raises:
            raise RuntimeError("boom")
        return self._fallback_plan
        """Perform find plan by start date."""

    def get_active_plan_for_profile(
        self,
        profile_id: int,
    ) -> Optional[Dict[str, Any]]:
        self.requested_profile = profile_id
        return self._active_plan
    """Represent StubDal."""


def test_returns_context_from_active_plan() -> None:
    start = date(2024, 6, 3)
    dal = StubDal(active_plan={"id": 12, "start_date": start})
    service = ApplicationPlanService(dal)

    context = service.get_plan_context(start + timedelta(days=1))

    assert context == PlanContext(plan_id=12, start_date=start)
    """Perform test returns context from active plan."""


def test_falls_back_to_lookup_by_week_start() -> None:
    week_start = date(2024, 7, 8)
    dal = StubDal(active_plan=None, fallback_plan={"id": 33, "start_date": None})
    service = ApplicationPlanService(dal)

    context = service.get_plan_context(week_start)

    assert context == PlanContext(plan_id=33, start_date=week_start)
    assert dal.requested_start == week_start
    """Perform test falls back to lookup by week start."""


def test_returns_none_when_no_plan_available() -> None:
    dal = StubDal(active_plan=None, fallback_plan=None, fallback_raises=False)
    service = ApplicationPlanService(dal)

    context = service.get_plan_context(date(2024, 8, 5))

    assert context is None
    """Perform test returns none when no plan available."""


def test_raises_data_access_error_when_dal_fails() -> None:
    dal = StubDal(active_plan=None, fallback_plan=None, fallback_raises=True)
    service = ApplicationPlanService(dal)

    with pytest.raises(DataAccessError):
        service.get_plan_context(date(2024, 8, 5))
    """Perform test raises data access error when dal fails."""


def test_profile_context_is_exact_and_never_uses_start_date_fallback() -> None:
    start = date(2024, 8, 5)
    dal = StubDal(
        active_plan={"id": 41_012, "start_date": start, "profile_id": 41},
        fallback_plan={"id": 77_012, "start_date": start, "profile_id": 77},
    )

    context = ApplicationPlanService(dal).get_plan_context_for_profile(41, start)

    assert context == PlanContext(plan_id=41_012, start_date=start)
    assert dal.requested_profile == 41
    assert dal.requested_start is None
