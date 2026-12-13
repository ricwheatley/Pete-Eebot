from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Dict, Optional

from psycopg import Error as PsycopgError

from pete_e.application.exceptions import DataAccessError
from pete_e.domain.data_access import DataAccessLayer
from pete_e.domain.validation import PlanContext, resolve_plan_context


@dataclass
class ApplicationPlanService:
    """Application-level helper that loads plan context for domain logic."""

    dal: DataAccessLayer

    def get_plan_context(self, week_start: date) -> Optional[PlanContext]:
        """Fetch the current plan context, falling back to the requested week."""

        plan: Optional[Dict[str, Any]] = None

        try:
            plan = self.dal.get_active_plan()
        except (PsycopgError, RuntimeError) as exc:
            raise DataAccessError("Failed to load active plan.") from exc

        context = resolve_plan_context(plan)
        if context:
            return context

        try:
            plan = self.dal.find_plan_by_start_date(week_start)
        except (PsycopgError, RuntimeError) as exc:
            raise DataAccessError("Failed to load plan for requested week.") from exc

        if plan is None:
            return None

        return resolve_plan_context(plan, default_start=week_start)

    def get_plan_context_for_profile(
        self,
        profile_id: int,
        week_start: date,
    ) -> Optional[PlanContext]:
        """Fetch only the active plan owned by one persisted profile."""

        getter = getattr(self.dal, "get_active_plan_for_profile", None)
        if not callable(getter):
            raise DataAccessError("Profile-owned active-plan reads are unavailable.")
        try:
            plan = getter(profile_id)
        except (PsycopgError, RuntimeError, ValueError) as exc:
            raise DataAccessError("Failed to load profile-owned active plan.") from exc
        return resolve_plan_context(plan)

