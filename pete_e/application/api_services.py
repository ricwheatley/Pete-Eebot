"""Application services powering the public API endpoints."""

from __future__ import annotations

from datetime import date, datetime, timedelta
import json
from decimal import Decimal
import re
import threading
import time
from typing import Any, Dict, Mapping

from pete_e.domain.workout_switch import switch_for
from pete_e.application.dated_training import read_training
from pete_e.application.trend_history import CHART_WINDOWS, HISTORY_DAYS, TrendHistory
from pete_e.config import settings
from pete_e.application.nutrition_service import build_nutrition_context_for_profile
from pete_e import trend_timing
from pete_e.application import alerts
from pete_e.application.profile_service import ProfileService, require_global_read
from pete_e.application.profile_health import ProfileHealthReader
from pete_e.application.profile_workouts import ProfileWorkoutReader
from pete_e.application.profile_running import ProfileRunningReader
from pete_e.application.running_goal import RunningGoalResolver
from pete_e.infrastructure.postgres_dal import PostgresDal
from pete_e.application.plan_read_model import PlanReadModel
from pete_e.application.exceptions import BadRequestError, DataAccessError, NotFoundError
from pete_e.domain.auth import AuthenticatedPrincipal
from pete_e.domain.evidence_provenance import AthleteReference
from pete_e.domain.profile import UserProfile
from pete_e.utils import converters
from pete_e.utils.coercion import coerce_numeric


_METRIC_UNITS = {
    "weight_kg": "kg",
    "body_fat_pct": "%",
    "muscle_pct": "%",
    "water_pct": "%",
    "fat_free_mass_kg": "kg",
    "fat_mass_kg": "kg",
    "muscle_mass_kg": "kg",
    "water_mass_kg": "kg",
    "bone_mass_kg": "kg",
    "bmr_kcal_day": "kcal/day",
    "steps": "count",
    "exercise_minutes": "min",
    "calories_active": "kcal",
    "calories_resting": "kcal",
    "stand_minutes": "min",
    "distance_m": "m",
    "flights_climbed": "count",
    "respiratory_rate": "breaths/min",
    "walking_hr_avg": "bpm",
    "blood_oxygen_saturation": "%",
    "wrist_temperature": "degC",
    "time_in_daylight": "min",
    "cardio_recovery": "bpm",
    "hr_resting": "bpm",
    "hrv_sdnn_ms": "ms",
    "vo2_max": "ml/kg/min",
    "hr_avg": "bpm",
    "hr_max": "bpm",
    "hr_min": "bpm",
    "sleep_total_minutes": "min",
    "sleep_asleep_minutes": "min",
    "sleep_rem_minutes": "min",
    "sleep_deep_minutes": "min",
    "sleep_core_minutes": "min",
    "sleep_awake_minutes": "min",
    "body_age_years": "years",
    "body_age_delta_years": "years",
    "strength_volume_kg": "kg",
}

_PRIMARY_FIELDS = (
    "weight_kg",
    "sleep_asleep_minutes",
    "hr_resting",
    "hrv_sdnn_ms",
)

_LOW_TRUST_FIELDS = {
    "body_fat_pct",
    "muscle_pct",
    "water_pct",
    "body_age_years",
    "body_age_delta_years",
    "calories_active",
    "calories_resting",
    "vo2_max",
}

_MODERATE_TRUST_FIELDS = {"steps", "stand_minutes", "flights_climbed", "time_in_daylight"}


def _metric_trust_level(metric_key: str) -> str:
    if metric_key in _LOW_TRUST_FIELDS:
        return "low"
    if metric_key in _MODERATE_TRUST_FIELDS:
        return "moderate"
    return "high"
    """Perform metric trust level."""


def _metric_source(metric_key: str) -> str:
    if metric_key in {"weight_kg", "body_fat_pct", "muscle_pct", "water_pct", "body_age_years"}:
        return "withings_or_body_age"
    if metric_key == "strength_volume_kg":
        return "jefit_or_archived_strength"
    return "apple_health"
    """Perform metric source."""


def _window_payload(*, end_date: date, days: int) -> dict[str, Any]:
    return {
        "start_date": (end_date - timedelta(days=days - 1)).isoformat(),
        "end_date": end_date.isoformat(),
        "days": days,
    }
    """Perform window payload."""


def _shape_metric_entry(metric_key: str, raw_value: Any) -> dict[str, Any]:
    value = _json_safe(coerce_numeric(raw_value))
    return {
        "value": value,
        "unit": _METRIC_UNITS.get(metric_key),
        "source": _metric_source(metric_key),
        "trust_level": _metric_trust_level(metric_key),
        "is_imputed": False,
        "data_quality": "missing" if value is None else "observed",
    }
    """Perform shape metric entry."""



def _json_safe(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value
    """Perform json safe."""


def _jefit_plan_context(target_date: date, status: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "date": target_date.isoformat(),
        "active_plan": status.get("routine")
        if status.get("routine_state") == "current"
        else None,
        "routine_state": status.get("routine_state"),
        "synced_at": _json_safe(status.get("synced")),
        "deload_due": False,
        "source": "jefit",
        "data_quality": status["state"],
    }


def _avg(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None
    """Perform avg."""


def _window_rows(rows: list[dict[str, Any]], start: date, end: date) -> list[dict[str, Any]]:
    selected: list[dict[str, Any]] = []
    for row in rows:
        row_date = converters.to_date(row.get("date"))
        if row_date is not None and start <= row_date <= end:
            selected.append(row)
    return selected
    """Perform window rows."""


def _numeric_values(rows: list[dict[str, Any]], field: str) -> list[float]:
    values: list[float] = []
    for row in rows:
        value = converters.to_float(row.get(field))
        if value is not None:
            values.append(value)
    return values
    """Perform numeric values."""


def _sum_field(rows: list[dict[str, Any]], field: str) -> float | None:
    values = _numeric_values(rows, field)
    return sum(values) if values else None
    """Perform sum field."""


class _DateParserMixin:
    """Shared helpers for services that accept ISO date strings."""

    @staticmethod
    def _parse_iso_date(value: str, field: str) -> date:
        try:
            return date.fromisoformat(value)
        except ValueError as exc:  # pragma: no cover - defensive re-raise
            raise BadRequestError(f"Invalid date value for '{field}': {value}", code="invalid_date") from exc
        """Perform parse iso date."""


class MetricsService(_DateParserMixin):
    """Read-only service exposing metrics related stored procedures."""

    def __init__(
        self,
        dal: PostgresDal,
        *,
        profile_service: ProfileService | None = None,
        running_goal_resolver: RunningGoalResolver | None = None,
    ):
        self._dal = dal
        self._profile_service = profile_service or ProfileService()
        self._trend_history = TrendHistory()
        self._running_goal_resolver = running_goal_resolver or RunningGoalResolver(
            settings_source=settings
        )
        """Initialize this object."""

    def training_dashboard(self, *, principal, target_date, include_plan=False):
        from pete_e.domain.workout_evidence import SavedActivity
        from zoneinfo import ZoneInfo

        profile = self._profile_service.resolve_profile(None, principal=principal)
        training = read_training(self._dal, profile.id) if include_plan else None
        status = training.status if training else self._dal.jefit_status(profile.id)
        view: dict[str, Any] = {
            k: status.get(k)
            for k in (
                "state",
                "synced",
                "attempted",
                "through",
                "updated",
                "workout",
                "routine_synced",
                "zone",
                "routine_state",
            )
        }
        zone = ZoneInfo(profile.timezone)
        for key in ("synced", "attempted", "updated", "workout", "routine_synced"):
            if view.get(key):
                view[key] = view[key].astimezone(zone)
        if include_plan:
            # Keep observations out of the stored prescription.
            plan = status.get("routine")
            if training:
                target_date = training.calendar.today
                view["today"] = target_date
                monday = target_date - timedelta(days=target_date.weekday())
                view["week"] = training.days(monday)
                view["next_seven"] = training.days(target_date)
                if not training.calendar.current:
                    plan = None
            if plan:
                plan = {
                    **plan,
                    "days": [{**day, "observed_dates": []} for day in plan["days"]],
                }
            view["routine"] = plan
            history = ProfileWorkoutReader(
                self._dal, profile, target_date - timedelta(days=27), target_date
            ).completed()
            sessions = (
                history.saved
                if isinstance(history, SavedActivity)
                else (history.evidence.completed if history.evidence else ())
            )
            view["sessions"] = []
            for session in reversed(sessions):
                refs = set(session.day_refs)
                matches = [
                    day
                    for day in (plan or {}).get("days", [])
                    if refs and refs <= {e["ref"] for e in day["exercises"]}
                ]
                performed = session.performed_at.astimezone(zone).date()
                if len(matches) == 1:
                    matches[0]["observed_dates"].append(performed)
                view["sessions"].append(
                    dict(
                        date=performed,
                        name=matches[0]["name"] if len(matches) == 1 else None,
                        sets=len(session.sets),
                        reps=sum(s.reps or 0 for s in session.sets),
                        seconds=session.duration_seconds,
                    )
                )
        return view

    def overview_for_profile(
        self,
        iso_date: str,
        *,
        principal: AuthenticatedPrincipal,
        profile_slug: str | None = None,
    ) -> Dict[str, Any]:
        """Return metrics derived from the authorized profile health scope."""

        target_date = self._parse_iso_date(iso_date, "date")
        profile = self._profile_service.resolve_profile(
            profile_slug,
            principal=principal,
        )
        try:
            columns, rows = ProfileHealthReader(
                self._dal,
                profile,
                target_date=target_date,
                include_global_strength=True,
            ).get_metrics_overview(target_date)
        except Exception as exc:
            raise DataAccessError("Failed to load profile metrics overview.") from exc
        return {"columns": columns, "rows": rows}

    def daily_summary_for_profile(
        self,
        iso_date: str,
        *,
        principal: AuthenticatedPrincipal,
        profile_slug: str | None = None,
    ) -> Dict[str, Any]:
        """Return one daily row from the authorized profile health scope."""

        target_date = self._parse_iso_date(iso_date, "date")
        with trend_timing.measure("profile"):
            profile = self._profile_service.resolve_profile(
                profile_slug,
                principal=principal,
            )
        try:
            row = ProfileHealthReader(
                self._dal,
                profile,
                target_date=target_date,
                include_global_strength=True,
            ).get_daily_summary(target_date)
        except Exception as exc:
            raise DataAccessError("Failed to load profile daily summary.") from exc
        return self._shape_daily_summary(row, target_date=target_date)

    def health_history_for_profile(
        self,
        start_date: date,
        end_date: date,
        *,
        principal: AuthenticatedPrincipal,
        profile_slug: str | None = None,
        warm: bool = False,
    ) -> list[dict[str, Any]]:
        """Return profile-authorized health history for an internal consumer."""

        with trend_timing.measure("profile"):
            profile = self._profile_service.resolve_profile(
                profile_slug,
                principal=principal,
            )

        from pete_e.domain.command_target import current_target

        try:
            if (
                profile.id is None or not profile.is_active or current_target() is not None
                or not principal.user or (
                    (end_date - start_date).days != HISTORY_DAYS
                    and (end_date - start_date).days + 1 not in CHART_WINDOWS
                )
            ):
                return [] if warm else ProfileHealthReader(
                    self._dal, profile, target_date=end_date,
                ).get_historical_data(start_date, end_date)
            # The reader includes six lead-in days for rolling body age. Only
            # health rows are reusable. Reapply workout ownership on every visit.
            reader = ProfileHealthReader(
                self._dal, profile, target_date=end_date, include_global_strength=False,
            )
            rows = self._trend_history.read(
                (profile, start_date, end_date),
                lambda: reader.get_historical_data(start_date, end_date),
                recent=lambda cutoff: reader.get_historical_data(cutoff, end_date),
                warm=warm,
            )
            return [] if warm else reader.chart_with_strength(rows, start_date, end_date)
        except Exception as exc:
            raise DataAccessError("Failed to load profile health history.") from exc

    @staticmethod
    def _shape_daily_summary(
        row: Mapping[str, Any] | None,
        *,
        target_date: date,
    ) -> Dict[str, Any]:
        if not row:
            return {
                "date": target_date.isoformat(),
                "metrics": {},
                "data_quality": {
                    "status": "missing",
                    "completeness_pct": 0.0,
                    "missing_fields": list(_PRIMARY_FIELDS),
                },
            }

        metrics: Dict[str, Any] = {}
        missing: list[str] = []
        for key, raw_value in row.items():
            if key in {"date", "connection_id", "strength_status", "strength_source"}:
                continue
            metric_entry = _shape_metric_entry(key, raw_value)
            if key in _PRIMARY_FIELDS and metric_entry["value"] is None:
                missing.append(key)
            if key == "strength_volume_kg" and row.get("strength_source"):
                metric_entry["source"] = row["strength_source"]
                if raw_value is not None:
                    metric_entry["data_quality"] = row["strength_status"]
            metrics[key] = metric_entry

        completeness = MetricsService._completeness_pct([dict(row)], _PRIMARY_FIELDS)
        return {
            "date": target_date.isoformat(),
            "metrics": metrics,
            "data_quality": {
                "status": "complete" if not missing else "partial",
                "completeness_pct": completeness,
                "missing_fields": missing,
            },
        }
        """Perform daily summary."""

    def recent_workouts(
        self,
        days: int = 14,
        iso_end_date: str | None = None,
        *,
        principal: AuthenticatedPrincipal,
        profile_slug: str | None = None,
    ) -> Dict[str, Any]:
        """Authorize the athlete before reading any workout evidence."""
        profile = self._profile_service.resolve_profile(profile_slug, principal=principal)
        end_date = self._parse_iso_date(iso_end_date, "end_date") if iso_end_date else date.today()
        return self._recent_workouts_for_profile(profile, days=days, end_date=end_date)

    def _recent_workouts_for_profile(
        self,
        profile: UserProfile,
        *,
        days: int,
        end_date: date,
    ) -> Dict[str, Any]:
        """Keep runs, archived observations and completed history separate."""

        resolved_days = max(1, min(days, 90))
        try:
            running = ProfileRunningReader(
                self._dal,
                profile,
            ).get_recent_running_workouts(
                days=resolved_days,
                end_date=end_date,
            )
            running_status = "available" if running else "empty"
        except Exception:
            # Running is optional coach-state context. Fail closed to the
            # existing insufficient-data shape without querying global runs.
            running = []
            running_status = "unavailable"
        reader = ProfileWorkoutReader(
            self._dal, profile, end_date - timedelta(days=resolved_days - 1), end_date
        )
        strength_facts = reader.strength()
        reason = strength_facts["status"]
        if reason == "unavailable":
            reason = "profile_scoped_evidence_not_available"
        elif strength_facts["workouts"]:
            reason = "source_owned_repetition_evidence"
        return {
            "completed_history": reader.completed().report() if profile.id is not None else None,
            "window": _window_payload(end_date=end_date, days=resolved_days),
            "running": _json_safe(running),
            "strength": _json_safe(strength_facts["workouts"]),
            "strength_evidence": _json_safe(
                {k: v for k, v in strength_facts.items() if k != "workouts"}
            ),
            "data_quality": {
                "running_available": bool(running),
                "strength_available": bool(strength_facts["workouts"]),
                "strength_status": strength_facts["status"],
                "strength_load_status": strength_facts["load_status"],
                "strength_reason": reason,
                "running_status": running_status,
            },
        }

    def coach_state(
        self,
        iso_date: str,
        *,
        principal: AuthenticatedPrincipal,
        profile_slug: str | None = None,
        resolved_profile: UserProfile | None = None,
        health_reader: ProfileHealthReader | None = None,
    ) -> Dict[str, Any]:
        target_date = self._parse_iso_date(iso_date, "date")
        # Reusing a resolved profile/reader is a trusted local composition seam.
        if resolved_profile is not None or health_reader is not None:
            if principal.kind != "machine" or not principal.can_read_all_profiles:
                raise NotFoundError("Profile not found.", code="profile_not_found")
        if resolved_profile is not None:
            profile = resolved_profile
        else:
            with trend_timing.measure("profile"):
                profile = self._profile_service.resolve_profile(
                    profile_slug,
                    principal=principal,
                )
        return self._coach_state_for_profile(target_date, profile, health_reader=health_reader)

    def bound_coach_state(
        self, iso_date: str, *, principal: AuthenticatedPrincipal, profile_id: int,
    ) -> Dict[str, Any]:
        target_date = self._parse_iso_date(iso_date, "date")
        profile = self._profile_service.resolve_coach_profile(profile_id, principal=principal)
        return self._coach_state_for_profile(target_date, profile, compact=True)

    def bound_coach_report(
        self, report: str, *, principal: AuthenticatedPrincipal, profile_id: int,
    ) -> Dict[str, Any]:
        profile = self._profile_service.resolve_coach_profile(profile_id, principal=principal, report=True)
        return self._report_for_profile(profile, report)

    def browser_coach_report(self, report: str, *, principal: AuthenticatedPrincipal, profile_id: int):
        if not principal.user or not principal.user.can_operate or report not in {"morning", "weekly"}:
            raise NotFoundError("Report unavailable.")
        profile = self._profile_service.resolve_profile(None, principal=principal)
        if not profile.id or profile.id != profile_id or not profile.is_active:
            raise NotFoundError("Profile unavailable.")
        return self._report_for_profile(profile, report)

    def _report_for_profile(self, profile, report):
        from pete_e.application.coach_reports import build_report

        goal = self._running_goal_resolver.resolve(AthleteReference(profile.id, profile.slug))
        return build_report(self._dal, profile, goal.running_goal, report, self._derive_coach_state)

    def trend_snapshot(
        self, target_date: date, *, principal: AuthenticatedPrincipal,
    ) -> Dict[str, Any]:
        """Live console fields only. Never share a reader across requests."""
        with trend_timing.measure("profile"):
            profile = self._profile_service.resolve_profile(None, principal=principal)
        reader = ProfileHealthReader(self._dal, profile, target_date=target_date, coach_only=True)
        state, _, _ = self._live_coaching(target_date, profile, health_reader=reader, emit_alerts=True)
        # The reader already holds today's scoped health and strength row.
        daily = self._shape_daily_summary(reader.get_daily_summary(target_date), target_date=target_date)
        return {
            "summary": state["summary"],
            "baselines": state["baselines"],
            "derived": state["derived"],
            "data_quality": state["data_quality"],
            "daily": daily,
        }

    def _live_coaching(
        self, target_date: date, profile: UserProfile, *,
        health_reader: ProfileHealthReader | None, emit_alerts: bool,
    ):
        history_start = target_date - timedelta(days=34)
        try:
            scoped_reader = health_reader or ProfileHealthReader(
                self._dal,
                profile,
                target_date=target_date,
                include_global_strength=True,
            )
            if health_reader is not None and health_reader.profile != profile:
                raise NotFoundError("Profile not found.", code="profile_not_found")
            rows = list(scoped_reader.get_historical_data(history_start, target_date) or [])
        except Exception as exc:
            raise DataAccessError("Failed to load coaching history.") from exc
        with trend_timing.measure("workouts"):
            workouts = self._recent_workouts_for_profile(
                profile,
                days=14,
                end_date=target_date,
            )
        with trend_timing.measure("plan"):
            plan_context = self.plan_context(
                target_date.isoformat(),
                profile_id=profile.id,
            )
        state = self._derive_coach_state(target_date, rows, workouts, plan_context, emit_alerts=emit_alerts)
        state.pop("readiness_reasons")
        return state, workouts, plan_context

    def _coach_state_for_profile(
        self, target_date: date, profile: UserProfile, *,
        health_reader: ProfileHealthReader | None = None, compact: bool = False,
    ) -> Dict[str, Any]:
        state, workouts, plan_context = self._live_coaching(
            target_date, profile, health_reader=health_reader, emit_alerts=not compact,
        )
        if compact:
            state["workout_data_quality"] = workouts["data_quality"]
            return state
        return {
            **state,
            "recent_workouts": workouts,
            "plan_context": plan_context,
            "nutrition": build_nutrition_context_for_profile(
                self._dal, target_date=target_date, profile_id=profile.id,
            ),
            "profile": profile.as_public_dict(),
            "goal_state": self._goal_state_for_profile(profile),
        }

    def _derive_coach_state(self, target_date, rows, workouts, plan_context, *, emit_alerts=False):
        last_7 = _window_rows(rows, target_date - timedelta(days=6), target_date)
        prev_7 = _window_rows(rows, target_date - timedelta(days=13), target_date - timedelta(days=7))
        last_28 = _window_rows(rows, target_date - timedelta(days=27), target_date)

        weight_7 = _avg(_numeric_values(last_7, "weight_kg"))
        weight_prev_7 = _avg(_numeric_values(prev_7, "weight_kg"))
        weight_rate = None
        if weight_7 is not None and weight_prev_7:
            weight_rate = ((weight_7 - weight_prev_7) / weight_prev_7) * 100.0

        sleep_values = _numeric_values(last_7, "sleep_asleep_minutes") or _numeric_values(last_7, "sleep_total_minutes")
        sleep_debt = sum(max(0.0, 420.0 - value) for value in sleep_values) if sleep_values else None

        rhr_7 = _avg(_numeric_values(last_7, "hr_resting"))
        rhr_28 = _avg(_numeric_values(last_28, "hr_resting"))
        hrv_7 = _avg(_numeric_values(last_7, "hrv_sdnn_ms"))
        hrv_28 = _avg(_numeric_values(last_28, "hrv_sdnn_ms"))
        rhr_delta = rhr_7 - rhr_28 if rhr_7 is not None and rhr_28 is not None else None
        hrv_delta = hrv_7 - hrv_28 if hrv_7 is not None and hrv_28 is not None else None

        run_load_7d = self._run_load(workouts.get("running", []), target_date=target_date, days=7)
        strength_load_7d = _sum_field(last_7, "strength_volume_kg")

        data_quality = self._coach_data_quality(
            rows=rows, last_7=last_7, target_date=target_date, emit_alerts=emit_alerts,
        )
        if plan_context.get("source") == "jefit":
            data_quality["jefit"] = plan_context["data_quality"]
            data_quality["jefit_synced_at"] = plan_context.get("synced_at")
            data_quality["jefit_routine"] = plan_context.get("routine_state")
            if data_quality["jefit"] != "current":
                data_quality["reliability_flag"] = "low"
        possible_underfueling = self._possible_underfueling(
            weight_rate=weight_rate,
            sleep_debt=sleep_debt,
            rhr_delta=rhr_delta,
            hrv_delta=hrv_delta,
        )
        readiness, reasons = self._readiness_decision(
            sleep_debt=sleep_debt,
            rhr_delta=rhr_delta,
            hrv_delta=hrv_delta,
            data_quality=data_quality,
            possible_underfueling=possible_underfueling,
        )

        state: Dict[str, Any] = {
            "date": target_date.isoformat(),
            "readiness_reasons": reasons,
            "summary": {
                "readiness_state": readiness,
                "data_reliability_flag": data_quality["reliability_flag"],
                "possible_underfueling_flag": possible_underfueling,
                # Compatibility only. A saved context cannot revive a Pete deload.
                "deload_due": False,
            },
            "derived": {
                "weight_rate_pct_bw_per_week": _json_safe(weight_rate),
                "sleep_debt_7d_minutes": _json_safe(sleep_debt),
                "rhr_delta_vs_28d_bpm": _json_safe(rhr_delta),
                "hrv_delta_vs_28d_ms": _json_safe(hrv_delta),
                "run_load_7d_km": _json_safe(run_load_7d),
                "strength_load_7d_kg": _json_safe(strength_load_7d),
            },
            "baselines": {
                "weight_avg_7d_kg": _json_safe(weight_7),
                "weight_avg_prev_7d_kg": _json_safe(weight_prev_7),
                "sleep_avg_7d_minutes": _json_safe(_avg(sleep_values)),
                "rhr_avg_7d_bpm": _json_safe(rhr_7),
                "rhr_avg_28d_bpm": _json_safe(rhr_28),
                "hrv_avg_7d_ms": _json_safe(hrv_7),
                "hrv_avg_28d_ms": _json_safe(hrv_28),
            },
            "data_quality": data_quality,
            "missing_subjective_inputs": [
                "pain_location_and_severity",
                "soreness_0_10",
                "hunger_0_10",
                "stress_0_10",
                "gi_issues",
                "schedule_changes",
            ],
            "coaching_notes": [
                "last_sync_at is the latest primary observation, not an upload timestamp. "
                "Latest observations: " + ", ".join(
                    f"{key}={max((str(r['date']) for r in rows if r.get(key) is not None and r.get('date')), default='missing')}"
                    for key in _PRIMARY_FIELDS
                ),
                "JEFIT saved sessions may be partial. Never infer missed sessions or lifetime records from missing observations.",
                "Use wearable calories only as a relative trend, not as a direct calorie target.",
                "Treat body composition percentages, body age, VO2max, and sleep stages as secondary context.",
                "Do not progress running intensity when sleep debt and recovery deltas are adverse.",
            ],
        }
        return state

    def goal_state(
        self,
        *,
        principal: AuthenticatedPrincipal,
        profile_slug: str | None = None,
    ) -> Dict[str, Any]:
        profile = self._profile_service.resolve_profile(profile_slug, principal=principal)
        return self._goal_state_for_profile(profile)

    def _goal_state_for_profile(self, profile: UserProfile) -> Dict[str, Any]:
        resolved_running_goal = self._running_goal_resolver.resolve(
            AthleteReference(profile_id=profile.id, profile_slug=profile.slug)
        ).running_goal
        switched = profile.id is not None and switch_for(self._dal,profile.id)
        return {
            "profile": profile.as_public_dict(),
            "running_goal": {
                "target_race": resolved_running_goal.target_race,
                "race_date": _json_safe(resolved_running_goal.race_date),
                "target_time": resolved_running_goal.target_time,
                "weight_loss_target_kg": _json_safe(
                    resolved_running_goal.weight_loss_target_kg
                ),
            },
            "body_composition_goal": {
                "goal_weight_kg": _json_safe(profile.goal_weight_kg),
                "height_cm": _json_safe(profile.height_cm),
            },
            "strength": {
                "training_maxes_kg": _json_safe(
                    {} if switched else self._latest_training_maxes(profile.id)
                ),
                "training_max_last_measured_at": _json_safe(
                    None if switched else self._latest_training_max_date(profile.id)
                ),
            },
            "performance_anchors": {} if profile.id is not None else {
                "current_half_marathon_marker": "02:15:00",
                "historical_half_marathon_pb": "01:42:30",
                "sub_3_marathon_half_equivalent": "01:26:20",
            },
        }
        """Perform goal state."""

    def user_notes(self, days: int = 14, *, principal: AuthenticatedPrincipal) -> Dict[str, Any]:
        require_global_read(principal)
        return {
            "window_days": max(1, min(days, 90)),
            "notes": [],
            "data_quality": {
                "status": "not_configured",
                "message": "Subjective notes are not currently persisted by Pete-Eebot.",
            },
        }
        """Perform user notes."""

    def plan_context(
        self,
        iso_date: str,
        *,
        profile_id: int | None = None,
    ) -> Dict[str, Any]:
        target_date = self._parse_iso_date(iso_date, "date")
        training = read_training(self._dal, profile_id)
        if training:
            return {
                **_jefit_plan_context(target_date, training.status),
                "active_plan": None,
                "jefit_schedule": _json_safe(training.days(target_date, 1)),
            }
        if profile_id and callable(getattr(type(self._dal), "jefit_status", None)):
            try:
                status = self._dal.jefit_status(profile_id)
            except Exception:
                status = {"state": "unavailable"}
            return _jefit_plan_context(target_date, status)
        active_plan_fn = getattr(
            self._dal,
            (
                "get_effective_active_plan_for_profile"
                if profile_id is not None
                else "get_active_plan"
            ),
            None,
        )
        plan = (
            active_plan_fn(profile_id)
            if profile_id is not None and callable(active_plan_fn)
            else active_plan_fn()
            if callable(active_plan_fn)
            else None
        )
        if not plan:
            return {
                "date": target_date.isoformat(),
                "active_plan": None,
                "deload_due": False,
                "data_quality": "missing_plan",
            }

        start = converters.to_date(plan.get("start_date"))
        weeks = int(plan.get("weeks") or 0)
        current_week = ((target_date - start).days // 7) + 1 if start else None
        if isinstance(current_week, int) and current_week < 1:
            current_week = 1
        public_plan = dict(plan)
        public_plan.pop("profile_id", None)
        public_plan.pop("command_target_id", None)
        return {
            "date": target_date.isoformat(),
            "active_plan": _json_safe(public_plan),
            "current_week_number": current_week,
            "total_weeks": weeks,
            # Preserve the legacy response shape without inferring a programme
            # or phase from the calendar. Only the stored week is observed.
            "mesocycle": None,
            "strength_phase": None,
            "deload_due": False,
            "next_deload_week_number": None,
            "data_quality": "observed",
        }
        """Perform plan context."""

    @staticmethod
    def _source_for_metric(key: str) -> str:
        return _metric_source(key)
        """Perform source for metric."""

    @staticmethod
    def _completeness_pct(rows: list[dict[str, Any]], fields: tuple[str, ...]) -> float:
        if not rows or not fields:
            return 0.0
        observed = 0
        possible = len(rows) * len(fields)
        for row in rows:
            observed += sum(1 for field in fields if row.get(field) is not None)
        return round((observed / possible) * 100.0, 1) if possible else 0.0
        """Perform completeness pct."""

    @staticmethod
    def _run_load(workouts: list[dict[str, Any]], *, target_date: date, days: int) -> float | None:
        start = target_date - timedelta(days=days - 1)
        total = 0.0
        seen = False
        for workout in workouts:
            workout_date = converters.to_date(workout.get("workout_date") or workout.get("start_time"))
            distance = converters.to_float(workout.get("total_distance_km"))
            if workout_date is None or distance is None:
                continue
            if start <= workout_date <= target_date:
                total += distance
                seen = True
        return total if seen else None
        """Perform run load."""

    def _coach_data_quality(
        self,
        *,
        rows: list[dict[str, Any]],
        last_7: list[dict[str, Any]],
        target_date: date,
        emit_alerts: bool = True,
    ) -> Dict[str, Any]:
        # A workout-only day must not advance the last health observation.
        last_dates = [
            observed for row in rows
            if any(row.get(field) is not None for field in _PRIMARY_FIELDS)
            and (observed := converters.to_date(row.get("date"))) is not None
        ]
        last_sync = max(last_dates) if last_dates else None
        stale_days = (target_date - last_sync).days if last_sync else None
        completeness = self._completeness_pct(last_7, _PRIMARY_FIELDS)
        reliability = "high"
        if stale_days is None or stale_days > 2 or completeness < 50.0:
            reliability = "low"
        elif stale_days > 0 or completeness < 80.0:
            reliability = "moderate"
        data_quality = {
            "last_sync_at": last_sync.isoformat() if last_sync else None,
            "stale_days": stale_days,
            "completeness_pct": completeness,
            "reliability_flag": reliability,
            "primary_fields": list(_PRIMARY_FIELDS),
        }
        if emit_alerts:
            alerts.emit_stale_ingest_if_needed(
                source="daily_summary",
                stale_days=stale_days,
                last_sync_at=data_quality["last_sync_at"],
                completeness_pct=completeness,
            )
        return data_quality
        """Perform coach data quality."""

    @staticmethod
    def _possible_underfueling(
        *,
        weight_rate: float | None,
        sleep_debt: float | None,
        rhr_delta: float | None,
        hrv_delta: float | None,
    ) -> bool:
        rapid_loss = weight_rate is not None and weight_rate <= -1.0
        recovery_worse = (sleep_debt is not None and sleep_debt >= 210) or (
            rhr_delta is not None and rhr_delta >= 4 and hrv_delta is not None and hrv_delta <= -5
        )
        return bool(rapid_loss and recovery_worse)
        """Perform possible underfueling."""

    @staticmethod
    def _readiness_decision(
        *,
        sleep_debt: float | None,
        rhr_delta: float | None,
        hrv_delta: float | None,
        data_quality: dict[str, Any],
        possible_underfueling: bool,
    ) -> tuple[str, list[str]]:
        if data_quality.get("reliability_flag") == "low":
            return "amber", ["low_data_reliability"]
        adverse_recovery = (
            sleep_debt is not None
            and sleep_debt >= 210
            and rhr_delta is not None
            and rhr_delta >= 4
            and hrv_delta is not None
            and hrv_delta <= -5
        )
        reasons = []
        if possible_underfueling:
            reasons.append("review_possible_underfueling")
        if adverse_recovery:
            reasons.append("sleep_debt_with_adverse_rhr_and_hrv")
        if reasons:
            return "red", reasons
        if sleep_debt is not None and sleep_debt >= 120:
            reasons.append("sleep_debt_at_least_120_min")
        if rhr_delta is not None and rhr_delta >= 3:
            reasons.append("resting_hr_at_least_3_bpm_above_baseline")
        return ("amber", reasons) if reasons else ("green", ["no_backoff_threshold_met"])

    def _latest_training_maxes(
        self,
        profile_id: int | None = None,
    ) -> Dict[str, Any]:
        if profile_id is not None:
            profile_getter = getattr(
                self._dal,
                "get_latest_training_maxes_for_profile",
                None,
            )
            if callable(profile_getter):
                return profile_getter(profile_id)
            return {}
        getter = getattr(self._dal, "get_latest_training_maxes", None)
        return getter() if callable(getter) else {}
        """Perform latest training maxes."""

    def _latest_training_max_date(
        self,
        profile_id: int | None = None,
    ) -> date | None:
        if profile_id is not None:
            profile_getter = getattr(
                self._dal,
                "get_latest_training_max_date_for_profile",
                None,
            )
            if callable(profile_getter):
                return profile_getter(profile_id)
            return None
        getter = getattr(self._dal, "get_latest_training_max_date", None)
        return getter() if callable(getter) else None
        """Perform latest training max date."""


class PlanService(_DateParserMixin):
    """Service for read-only access to stored plan snapshots."""

    def __init__(self, dal: PostgresDal):
        self._dal = dal
        self._read_model = PlanReadModel(dal)
        """Initialize this object."""

    def _with_routine(self, payload: Dict[str, Any], profile_id: int | None) -> Dict[str, Any]:
        # Fenced previews already have their routine and dates from one snapshot.
        if "jefit_schedule" in payload or profile_id is None:
            return payload
        if callable(getattr(type(self._dal), "jefit_status", None)):
            status = self._dal.jefit_status(profile_id)
            payload["current_routine"] = status.get("routine")
            payload["jefit_status"] = status["state"]
            payload["routine_state"] = status.get("routine_state")
        return payload

    def for_day(
        self,
        iso_date: str,
        *,
        profile_id: int | None = None,
    ) -> Dict[str, Any]:
        target_date = self._parse_iso_date(iso_date, "date")
        try:
            payload = self._read_model.plan_for_day(target_date, profile_id=profile_id)
            return self._with_routine(payload, profile_id)
        except Exception as exc:
            raise DataAccessError("Failed to load plan for requested day.") from exc
        """Perform for day."""

    def for_week(
        self,
        iso_start_date: str,
        *,
        profile_id: int | None = None,
    ) -> Dict[str, Any]:
        target_date = self._parse_iso_date(iso_start_date, "start_date")
        try:
            payload = self._read_model.plan_for_week(target_date, profile_id=profile_id)
            return self._with_routine(payload, profile_id)
        except Exception as exc:
            raise DataAccessError("Failed to load plan for requested week.") from exc
        """Perform for week."""

    def decision_trace_for_profile(
        self,
        *,
        profile_id: int | None,
        plan_id: int,
        week_number: int,
    ) -> Dict[str, Any]:
        try:
            payload = self._read_model.decision_trace_for_profile(
                profile_id=profile_id,
                plan_id=plan_id,
                week_number=week_number,
            )
        except Exception as exc:
            raise DataAccessError("Failed to load decision trace for requested week.") from exc
        if payload is None:
            raise NotFoundError("Plan not found.", code="plan_not_found")
        return payload


class StatusService:
    """Service wrapper for status checks to align with API layers."""

    def __init__(self, dal: PostgresDal):
        self._dal = dal
        self._status_cache_lock = threading.Lock()
        self._status_cache_expires_at = 0.0
        self._status_cache_results = None
        """Initialize this object."""

    def run_checks(self, timeout: float):  # pragma: no cover - integration exercised elsewhere
        # Deferred import to avoid a circular dependency during module import in tests
        from pete_e.cli.status import run_status_checks

        return run_status_checks(timeout=timeout)
        """Perform run checks."""

    def run_checks_cached(self, timeout: float, *, cache_seconds: float):
        """Return a bounded TTL snapshot, with one provider refresh at a time."""

        now = time.monotonic()
        if self._status_cache_results is not None and now < self._status_cache_expires_at:
            return list(self._status_cache_results)
        with self._status_cache_lock:
            now = time.monotonic()
            if self._status_cache_results is not None and now < self._status_cache_expires_at:
                return list(self._status_cache_results)
            results = list(self.run_checks(timeout))
            self._status_cache_results = tuple(results)
            self._status_cache_expires_at = time.monotonic() + max(0.0, float(cache_seconds))
            return results

    def health_deliveries(self, profile: UserProfile, *, principal: AuthenticatedPrincipal):
        require_global_read(principal)
        if profile.id is None or not profile.is_active:
            raise DataAccessError("No active profile")
        evidence = self._dal.health_delivery_evidence(profile.id)
        job = evidence.pop("job")
        if job:
            summary = _parse_sync_summary_line(job["result_summary"] or "") or {}
            outcome = summary.get("source_statuses", {}).get("Withings")
            if not outcome and job["operation"] in {"withings_sync", "withings-sync"}:
                outcome = {"failed": "failed", "timeout": "failed"}.get(job["status"])
            if outcome in {"ok", "failed"}:
                evidence.update(outcome=outcome, completed=job["completed_at"])
        return evidence

    def last_sync_outcome(self, lines: int = 500) -> Dict[str, Any]:
        """Return the latest persisted sync summary from logs or durable sync jobs."""

        log_path = settings.log_path
        if not log_path.exists():
            job_fallback = self._last_sync_outcome_from_jobs()
            if job_fallback:
                return job_fallback
            return {
                "status": "missing",
                "source_statuses": {},
                "failed_sources": [],
                "message": f"Log file not found: {log_path}",
            }

        try:
            with log_path.open("r", encoding="utf-8") as log_file:
                log_lines = log_file.readlines()
        except Exception as exc:
            return {
                "status": "unavailable",
                "source_statuses": {},
                "failed_sources": [],
                "message": str(exc),
            }

        for line in reversed(log_lines[-max(1, lines) :]):
            parsed = _parse_sync_summary_line(line)
            if parsed:
                return parsed

        job_fallback = self._last_sync_outcome_from_jobs()
        if job_fallback:
            return job_fallback

        return {
            "status": "missing",
            "source_statuses": {},
            "failed_sources": [],
            "message": "No sync summary found in recent logs.",
        }

    def _last_sync_outcome_from_jobs(self) -> Dict[str, Any] | None:
        """Fallback to the latest completed sync job summary when logs rotate."""
        list_recent = getattr(self._dal, "list_recent_jobs", None)
        if not callable(list_recent):
            return None
        try:
            jobs = list_recent(limit=100)
        except Exception:
            return None
        for job in jobs or []:
            if str(getattr(job, "operation", "")).strip().lower() != "sync":
                continue
            summary_text = str(getattr(job, "result_summary", "") or "").strip()
            if not summary_text:
                continue
            parsed = _parse_sync_summary_line(summary_text)
            if parsed:
                parsed.setdefault("message", "Recovered from durable sync job record.")
                return parsed
        return None


_SYNC_SUMMARY_RE = re.compile(
    r"Sync summary:\s*run=(?P<label>[^|]+)\|\s*days=(?P<days>\d+)\s*\|"
    r"\s*attempts=(?P<attempts>\d+)\s*\|\s*result=(?P<result>[^|]+)\|(?P<sources>.*)$"
)
_LOG_TIMESTAMP_RE = re.compile(r"^\[(?P<timestamp>[^\]]+)\]")


def _parse_sync_summary_line(line: str) -> Dict[str, Any] | None:
    summary_text, timestamp = _sync_summary_text_and_timestamp(line)
    if not summary_text:
        return None

    summary_line = summary_text.splitlines()[0]
    match = _SYNC_SUMMARY_RE.search(summary_line)
    if not match:
        return None

    source_statuses: Dict[str, str] = {}
    sources_fragment = match.group("sources").strip()
    if sources_fragment and sources_fragment != "sources=unreported":
        for token in sources_fragment.split(","):
            source, separator, status = token.strip().partition("=")
            if separator and source:
                source_statuses[source.strip()] = _clean_sync_source_status(status)

    result = match.group("result").strip().lower()
    failed_sources = sorted(
        source for source, status in source_statuses.items() if str(status).lower() == "failed"
    )
    return {
        "status": "observed",
        "ran_at": timestamp,
        "label": match.group("label").strip(),
        "days": int(match.group("days")),
        "attempts": int(match.group("attempts")),
        "success": result == "success",
        "result": result,
        "source_statuses": source_statuses,
        "failed_sources": failed_sources,
        "summary": summary_text.strip(),
    }


def _sync_summary_text_and_timestamp(line: str) -> tuple[str | None, str | None]:
    try:
        payload = json.loads(line)
    except json.JSONDecodeError:
        payload = None

    if isinstance(payload, dict):
        message = payload.get("message")
        if message is None:
            return None, str(payload.get("timestamp") or "") or None
        return str(message), str(payload.get("timestamp") or "") or None

    timestamp_match = _LOG_TIMESTAMP_RE.search(line)
    timestamp = timestamp_match.group("timestamp") if timestamp_match else None
    return line, timestamp


def _clean_sync_source_status(status: str) -> str:
    text = str(status or "unknown").strip()
    text = text.splitlines()[0].strip()
    text = text.replace("\\n", "\n").splitlines()[0].strip()
    text = text.rstrip('"} ]')
    return text or "unknown"
