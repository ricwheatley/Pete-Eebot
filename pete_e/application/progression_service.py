from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from typing import Any, Dict, Iterable, List

from pete_e.application.profile_health import ProfileHealthReadError, ProfileHealthReader
from pete_e.config import settings
from pete_e.domain.data_access import DataAccessLayer
from pete_e.domain.profile import UserProfile, profile_from_settings
from pete_e.domain.progression import PlanProgressionDecision, calibrate_plan_week
from pete_e.infrastructure import log_utils
from pete_e.utils import converters


def _extract_exercise_ids(rows: Iterable[Dict[str, Any]]) -> List[int]:
    ids: List[int] = []
    seen: set[int] = set()
    for row in rows:
        ex_id = row.get("exercise_id")
        if ex_id is None:
            continue
        try:
            value = int(ex_id)
        except (TypeError, ValueError):
            continue
        if value not in seen:
            seen.add(value)
            ids.append(value)
    return ids
    """Perform extract exercise ids."""


class ProgressionService:
    """Application service that prepares data for progression logic."""

    def __init__(
        self,
        dal: DataAccessLayer,
        *,
        profile_source: object | None = None,
        settings_source: object = settings,
    ) -> None:
        self._dal = dal
        if profile_source is None and getattr(dal, "pool", None) is not None:
            from pete_e.infrastructure.profile_repository import (
                PostgresProfileRepository,
            )

            profile_source = PostgresProfileRepository(pool=getattr(dal, "pool"))
        self._profile_source = profile_source
        self._settings = settings_source
        """Initialize this object."""

    def calibrate_plan_week(
        self,
        plan_id: int,
        week_number: int,
        *,
        persist: bool = True,
    ) -> PlanProgressionDecision:
        rows = self._dal.get_plan_week_rows(plan_id, week_number)
        if not rows:
            return PlanProgressionDecision(notes=[], updates=[], persisted=False)

        exercise_ids = _extract_exercise_ids(rows)
        lift_history = {}
        if exercise_ids:
            lift_history = self._dal.load_lift_log(exercise_ids=exercise_ids)

        recent_metrics, baseline_metrics = self._load_recovery_history(rows)

        decision = calibrate_plan_week(
            rows,
            lift_history=lift_history,
            recent_metrics=recent_metrics,
            baseline_metrics=baseline_metrics,
        )

        if not persist or not decision.updates:
            return decision

        payload = [
            {"workout_id": item.workout_id, "target_weight_kg": item.after}
            for item in decision.updates
        ]

        persisted = False
        try:
            self._dal.update_workout_targets(payload)
        except Exception as exc:  # pragma: no cover - defensive guardrail
            log_utils.log_message(
                f"Failed to update workout targets: {exc}",
                "ERROR",
            )
        else:
            persisted = True
            try:
                self._dal.refresh_plan_view()
            except Exception as exc:  # pragma: no cover - defensive guardrail
                log_utils.log_message(
                    f"Failed to refresh plan view after progression updates: {exc}",
                    "WARN",
                )

        if persisted:
            return replace(decision, persisted=True)
        return decision
        """Perform calibrate plan week."""

    def _load_recovery_history(
        self,
        rows: List[Dict[str, Any]],
    ) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """Use plan ownership when the DAL exposes the Stage 10 row contract."""

        first = rows[0]
        if (
            "plan_profile_id" not in first
            or not callable(
                getattr(self._dal, "get_health_history_for_profile", None)
            )
        ):
            # Compatibility for genuinely legacy/test adapters that carry no
            # plan ownership marker and predate the profile-aware boundary.
            return (
                self._dal.get_historical_metrics(7),
                self._dal.get_historical_metrics(
                    int(getattr(self._settings, "BASELINE_DAYS", settings.BASELINE_DAYS))
                ),
            )

        profile = self._resolve_plan_health_profile(first.get("plan_profile_id"))
        week_start = converters.to_date(first.get("week_start"))
        history_end = (
            week_start - timedelta(days=1)
            if week_start is not None
            else date.today()
        )
        reader = ProfileHealthReader(
            self._dal,
            profile,
            target_date=history_end,
            include_global_strength=False,
        )
        return (
            reader.get_historical_metrics(7),
            reader.get_historical_metrics(
                int(getattr(self._settings, "BASELINE_DAYS", settings.BASELINE_DAYS))
            ),
        )

    def _resolve_plan_health_profile(self, profile_id: object) -> UserProfile:
        if profile_id is None:
            return profile_from_settings(self._settings)
        if isinstance(profile_id, bool):
            raise ProfileHealthReadError("Plan health ownership is unavailable.")
        try:
            resolved_id = int(profile_id)
        except (TypeError, ValueError) as exc:
            raise ProfileHealthReadError("Plan health ownership is unavailable.") from exc
        loader = getattr(self._profile_source, "get_profile_by_id", None)
        if not callable(loader):
            raise ProfileHealthReadError("Exact plan-owner profile lookup is unavailable.")
        profile = loader(resolved_id)
        if profile is None or profile.id != resolved_id:
            raise ProfileHealthReadError("Exact plan-owner profile lookup failed.")
        return profile
