"""Profile-scoped health history used by user-facing coaching output."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import date, timedelta
from typing import Any, cast

from pete_e import trend_timing
from pete_e.application.profile_workouts import ProfileWorkoutReader
from pete_e.domain import metrics_service as metrics_analysis
from pete_e.domain.body_age import calculate_body_age
from pete_e.domain.profile import UserProfile
from pete_e.utils import converters


_OVERVIEW_COLUMNS = (
    "metric_name",
    "yesterday_value",
    "day_before_value",
    "avg_7d",
    "avg_14d",
    "avg_28d",
    "abs_change_d1",
    "pct_change_d1",
    "abs_change_7d",
    "pct_change_7d",
    "all_time_high",
    "all_time_low",
    "six_month_high",
    "six_month_low",
    "three_month_high",
    "three_month_low",
    "moving_avg_7d",
    "moving_avg_28d",
    "moving_avg_90d",
)

_DAILY_OVERVIEW_METRICS = (
    "weight",
    "body_fat_pct",
    "muscle_pct",
    "water_pct",
    "steps",
    "exercise_minutes",
    "calories_active",
    "calories_resting",
    "stand_minutes",
    "distance_m",
    "flights_climbed",
    "respiratory_rate",
    "walking_hr_avg",
    "blood_oxygen_saturation",
    "wrist_temperature",
    "time_in_daylight",
    "cardio_recovery",
    "resting_heart_rate",
    "hrv_sdnn_ms",
    "vo2_max",
    "hr_avg",
    "hr_max",
    "hr_min",
    "sleep_total_minutes",
    "sleep_asleep_minutes",
    "sleep_rem_minutes",
    "sleep_deep_minutes",
    "sleep_core_minutes",
    "sleep_awake_minutes",
    "body_age_years",
    "body_age_delta_years",
    "strength_volume",
)

_BODY_AGE_INPUT_FIELDS = (
    "weight_kg",
    "body_fat_pct",
    "muscle_pct",
    "muscle_mass_kg",
    "visceral_fat_index",
    "steps",
    "exercise_minutes",
    "hr_resting",
    "hrv_sdnn_ms",
    "sleep_asleep_minutes",
    "vo2_max",
)


class ProfileHealthReadError(RuntimeError):
    """Raised when exact profile-aware health persistence is unavailable."""


class _RowsSource:
    def __init__(self, rows: Sequence[Mapping[str, Any]]) -> None:
        self._rows = rows

    def get_historical_data(self, _start_date: date, _end_date: date) -> list[dict[str, Any]]:
        return [dict(row) for row in self._rows]


class ProfileHealthReader:
    """Expose legacy-shaped summary methods over an exact profile health scope.

    Health and optional strength use exact profile readers. The retained
    include_global_strength keyword now controls only scoped strength; no global
    strength join or overview is permitted, including in trusted messaging.
    """

    def __init__(
        self,
        dal: object,
        profile: UserProfile,
        *,
        target_date: date,
        include_global_strength: bool = True,
        include_sleep_times: bool = False,
        coach_only: bool = False,
    ) -> None:
        self._include_sleep_times = include_sleep_times
        self._coach_only = coach_only
        self._dal = dal
        self._profile = profile
        self._target_date = target_date
        self._include_global_strength = include_global_strength
        self._cache_start: date | None = None
        self._cache_end: date | None = None
        self._cache_rows: list[dict[str, Any]] = []

    @property
    def profile(self) -> UserProfile:
        return self._profile

    def get_daily_summary(self, target_date: date) -> dict[str, Any] | None:
        rows = self.get_historical_data(target_date, target_date)
        return rows[0] if rows else None

    def get_historical_metrics(self, days: int) -> list[dict[str, Any]]:
        resolved_days = max(1, int(days))
        start_date = self._target_date - timedelta(days=resolved_days - 1)
        return self.get_historical_data(start_date, self._target_date)

    def get_historical_data(
        self,
        start_date: date,
        end_date: date,
    ) -> list[dict[str, Any]]:
        if start_date > end_date:
            return []
        if (
            self._cache_start is None
            or self._cache_end is None
            or start_date < self._cache_start
            or end_date > self._cache_end
        ):
            self._load(start_date, end_date)
        return [
            dict(row)
            for row in self._cache_rows
            if start_date <= cast(date, row["date"]) <= end_date
        ]

    def get_metrics_overview(
        self,
        reference_date: date,
    ) -> tuple[list[str], list[tuple[Any, ...]]]:
        rows = self.get_historical_data(date(2000, 1, 1), reference_date)
        analyzed = metrics_analysis.get_metrics_overview(
            cast(Any, _RowsSource(rows)),
            reference_date=reference_date,
        )
        rows_by_date = {
            row.get("date"): row
            for row in rows
            if isinstance(row.get("date"), date)
        }
        metric_specs = getattr(metrics_analysis, "_METRIC_SPECS")
        for metric_name, stats in analyzed.items():
            field, transform = metric_specs[metric_name]
            current = self._overview_value(
                rows_by_date.get(reference_date),
                field,
                transform,
            )
            previous = self._overview_value(
                rows_by_date.get(reference_date - timedelta(days=1)),
                field,
                transform,
            )
            stats["yesterday_value"] = current
            stats["day_before_value"] = previous
            change = current - previous if current is not None and previous is not None else None
            stats["abs_change_d1"] = change
            stats["pct_change_d1"] = (
                (change / previous) * 100.0
                if change is not None and previous not in (None, 0)
                else None
            )
        overview_rows = [
            tuple(metric_name if column == "metric_name" else analyzed[metric_name].get(column)
                  for column in _OVERVIEW_COLUMNS)
            for metric_name in _DAILY_OVERVIEW_METRICS
            if metric_name in analyzed
        ]

        return list(_OVERVIEW_COLUMNS), overview_rows

    @staticmethod
    def _overview_value(
        row: Mapping[str, Any] | None,
        field: str,
        transform: object,
    ) -> float | None:
        if row is None:
            return None
        raw_value = row.get(field)
        if callable(transform):
            return cast(Any, transform)(raw_value)
        return converters.to_float(raw_value)

    def _load(self, start_date: date, end_date: date) -> None:
        health_loader = getattr(self._dal, "get_health_history_for_profile", None)
        if not callable(health_loader):
            raise ProfileHealthReadError(
                "Profile-aware health persistence is unavailable."
            )

        # The console coaching inputs do not include rolling body age.
        health_start = start_date if self._coach_only else start_date - timedelta(days=6)
        with trend_timing.measure("health"):
            raw_health = health_loader(
                self._profile.id,
                health_start,
                end_date,
                timezone_name=self._profile.timezone,
                **({"coach_only": True} if self._coach_only else {}),
                **({"include_sleep_times": True} if self._include_sleep_times else {}),
            )
            health_rows = [dict(row) for row in cast(Iterable[Mapping[str, Any]], raw_health or ())]
        if not self._coach_only:
            self._attach_body_age(health_rows)

        by_date = {
            cast(date, row["date"]): row
            for row in health_rows
            if isinstance(row.get("date"), date) and row["date"] >= start_date
        }
        if self._include_global_strength:
            self._add_strength(by_date, start_date, end_date)
        self._cache_start = start_date
        self._cache_end = end_date
        self._cache_rows = [by_date[key] for key in sorted(by_date)]

    def chart_with_strength(
        self, health: list[dict[str, Any]], start_date: date, end_date: date
    ) -> list[dict[str, Any]]:
        """Join live profile workout evidence onto detached chart rows only."""
        by_date = {row["date"]: row for row in health}
        self._add_strength(by_date, start_date, end_date)
        return [by_date[key] for key in sorted(by_date)]

    def _add_strength(self, by_date, start_date: date, end_date: date) -> None:
        for row in by_date.values():
            row.update(strength_volume_kg=None, strength_status="unavailable")
        try:
            with trend_timing.measure("strength"):
                strength_rows = ProfileWorkoutReader(
                    self._dal, self._profile, start_date, end_date
                ).daily()
        except Exception:
            strength_rows = []
        for row in strength_rows:
            by_date.setdefault(row["date"], {"date": row["date"]}).update(row)

    def _attach_body_age(self, rows: list[dict[str, Any]]) -> None:
        if self._profile.date_of_birth is None:
            # The standalone estimator assumes age 40. It is not a measured input.
            return
        rows.sort(key=lambda row: cast(date, row["date"]))
        window: list[dict[str, Any]] = []
        for row in rows:
            target = row.get("date")
            if not isinstance(target, date):
                continue
            window_start = target - timedelta(days=6)
            window = [
                candidate
                for candidate in window
                if isinstance(candidate.get("date"), date)
                and candidate["date"] >= window_start
            ]
            if any(row.get(field) is not None for field in _BODY_AGE_INPUT_FIELDS):
                window.append(row)
            if row.get("body_age_years") is not None:
                continue
            if not window:
                continue
            calculated = calculate_body_age(
                window,
                [],
                {"birth_date": self._profile.date_of_birth},
            )
            row["body_age_years"] = calculated.get("body_age_years")
            row["body_age_delta_years"] = calculated.get("age_delta_years")


__all__ = ["ProfileHealthReadError", "ProfileHealthReader"]
