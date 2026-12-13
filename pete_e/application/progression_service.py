from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from typing import Any, Dict, Iterable, List

from pete_e.application.profile_health import (
    ProfileHealthReadError,
    ProfileHealthReader,
)
from pete_e.config import settings
from pete_e.domain.data_access import DataAccessLayer
from pete_e.domain.provider_connection import ConnectionUnavailable
from pete_e.domain.strength_facts import evidence_status
from pete_e.domain.profile import UserProfile, profile_from_settings
from pete_e.domain.progression import PlanProgressionDecision, calibrate_plan_week
from pete_e.infrastructure import log_utils
from pete_e.utils import converters


def _extract_exercise_ids(rows: Iterable[Dict[str, Any]]) -> List[int]:
    ids: List[int] = []
    seen: set[int] = set()
    for row in rows:
        rule = (row.get("details") or {}).get("performance")
        if rule and (
            rule["kind"] != "weighted_repetitions" or rule["laterality"] != "bilateral"
        ):
            continue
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

        if "plan_profile_id" not in rows[0]:
            raise ConnectionUnavailable(
                "Calibration requires authoritative plan ownership"
            )
        if rows[0]["plan_profile_id"] is None:
            # Explicit retained null-plan lane; never select a default/source owner.
            history = self._dal.load_lift_log(exercise_ids=_extract_exercise_ids(rows))
            return self._calibrate(rows, history, persist=persist)
        week_start = converters.to_date(rows[0].get("week_start"))
        if week_start is None:
            raise ConnectionUnavailable("Calibration observation cutoff is unavailable")
        with self._dal.wger_evidence_for_plan(
            plan_id,
            exercise_ids=_extract_exercise_ids(rows),
            start_date=None,
            end_date=week_start - timedelta(days=1),
        ) as evidence:
            if evidence.binding.profile_id != rows[0]["plan_profile_id"]:
                raise ConnectionUnavailable("Calibration evidence owner mismatch")
            status = evidence_status(evidence)
            if status != "available":
                return PlanProgressionDecision(
                    notes=[
                        f"Scoped repetition evidence is {status}; calibration unavailable."
                    ],
                    updates=[],
                    persisted=False,
                )
            try:
                history = evidence.lift_history()
            except ValueError:
                return PlanProgressionDecision(
                    notes=[
                        "Incompatible performance history; calibration unavailable."
                    ],
                    updates=[],
                    persisted=False,
                )
            # Unknown load must not enter the legacy progression formula as zero.
            history = {
                key: [{**row, "weight": row["weight_kg"]} for row in entries]
                for key, entries in history.items()
                if all(row.get("weight_kg") is not None for row in entries)
            }
            return self._calibrate(
                rows,
                history,
                persist=persist,
                evidence=evidence,
                plan_id=plan_id,
            )

    def _calibrate(self, rows, lift_history, *, persist, evidence=None, plan_id=None):
        recent_metrics, baseline_metrics = self._load_recovery_history(rows)

        decision = calibrate_plan_week(
            rows,
            lift_history=lift_history,
            recent_metrics=recent_metrics,
            baseline_metrics=baseline_metrics,
        )

        if evidence is not None and decision.updates:
            from pete_e.infrastructure.equipment_repository import calibration_load

            # A null target is not permission to invent a weighted prescription.
            updates = [item for item in decision.updates if item.before is not None]
            with self._dal.pool.connection() as conn:
                audits = calibration_load(conn, evidence.binding.profile_id, updates)
            effective = [
                replace(item, after=audit["prescribed_kg"], load_audit=audit)
                for item, audit in zip(updates, audits)
                if item.before != audit["prescribed_kg"]
            ]
            decision = replace(
                decision,
                updates=effective,
                notes=[
                    f"{item.name}: {item.before} kg -> {item.after} kg"
                    for item in effective
                ],
            )

        if not persist or not decision.updates:
            return decision

        payload = [
            {"workout_id": item.workout_id, "target_weight_kg": item.after}
            for item in decision.updates
        ]

        persisted = False
        try:
            if evidence is None:
                self._dal.update_workout_targets(payload)
            else:
                self._dal.persist_wger_calibration(
                    evidence,
                    plan_id=plan_id,
                    updates=decision.updates,
                )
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
        if "plan_profile_id" not in first or not callable(
            getattr(self._dal, "get_health_history_for_profile", None)
        ):
            return [], []

        profile = self._resolve_plan_health_profile(first.get("plan_profile_id"))
        week_start = converters.to_date(first.get("week_start"))
        history_end = (
            week_start - timedelta(days=1) if week_start is not None else date.today()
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
            raise ProfileHealthReadError(
                "Plan health ownership is unavailable."
            ) from exc
        loader = getattr(self._profile_source, "get_profile_by_id", None)
        if not callable(loader):
            raise ProfileHealthReadError(
                "Exact plan-owner profile lookup is unavailable."
            )
        profile = loader(resolved_id)
        if profile is None or profile.id != resolved_id:
            raise ProfileHealthReadError("Exact plan-owner profile lookup failed.")
        return profile
