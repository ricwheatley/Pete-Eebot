"""Read-only report composition. No command targets, sync jobs, voice or delivery."""

from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from pete_e.application.api_services import (
    _METRIC_UNITS,
    _avg,
    _metric_source,
    _jefit_plan_context,
    _numeric_values,
    _window_rows,
)
from pete_e.application.coach_sessions import comparison, exercise_labels, local_runs, observed, plan, routine
from pete_e.application.daily_summary import DailySummaryRenderProfile, DailySummarySupplementalBuilder
from pete_e.application.nutrition_service import _window_summary
from pete_e.application.profile_health import ProfileHealthReader
from pete_e.domain.morning_coach import build_morning_training_adjustment
from pete_e.domain.workout_switch import switch_for

DAY = timedelta(days=1)
WEEK = 7 * DAY
RECOVERY = (
    "weight_kg",
    "sleep_asleep_minutes",
    "sleep_total_minutes",
    "hr_resting",
    "hrv_sdnn_ms",
    "strength_volume_kg",
)
NUTRIENTS = ("protein_g", "carbs_g", "fat_g", "fiber_g", "alcohol_g", "calories_est")


def health_window(rows, start, end, keys=RECOVERY):
    selected = _window_rows(rows, start, end)
    metrics = []
    for key in keys:
        observations = [r for r in selected if r.get(key) is not None]
        values = _numeric_values(observations, key)
        last = observations[-1]["date"] if values else None
        status = "missing"
        if last:
            status = "observed" if len(values) == (end - start).days + 1 else "partial"
            if key != "strength_volume_kg" and (end - last).days > 2:
                status = "stale"
            elif key == "strength_volume_kg" and any(
                r.get("strength_status") == "partial" for r in observations
            ):
                status = "partial"
        metrics.append(
            dict(
                metric=key,
                source=_metric_source(key),
                unit=_METRIC_UNITS[key],
                n=len(values),
                mean=_avg(values),
                latest=values[-1] if values else None,
                last_date=last,
                status=status,
            )
        )
    return dict(start=start, end=end, metrics=metrics)


def latest_sleep(rows, today, zone):
    night = next(
        (
            r
            for r in reversed(rows)
            if r.get("sleep_total_minutes") is not None or r.get("sleep_asleep_minutes") is not None
        ),
        None,
    )
    if night is None:
        return None
    start, end = night.get("sleep_start"), night.get("sleep_end")
    minutes = {
        k: night.get("sleep_" + k + "_minutes")
        for k in ("asleep", "total", "awake", "deep", "core", "rem")
    }
    # A stage sum describes recorded time, never proof of full sensor coverage.
    stages = [minutes[k] for k in ("core", "deep", "rem", "awake")]
    status = "stale" if night["date"] < today else "partial"
    return dict(
        date=night["date"],
        start=start.astimezone(zone) if start else None,
        end=end.astimezone(zone) if end else None,
        minutes=minutes,
        classified_minutes=sum(stages) if None not in stages else None,
        elapsed_minutes=(end.timestamp() - start.timestamp()) / 60 if start and end else None,
        coverage=status,
        full_night_confirmed=None,
    )


def nutrition(days, start, end):
    logged = [r for r in days if start <= r["date"] <= end and r["meals_logged"]]
    summary = _window_summary(logged)
    gap = (end - start).days + 1 - len(logged)
    return dict(
        start=start,
        end=end,
        logged_day_averages=summary,
        logged_dates=[r["date"] for r in logged],
        observations={k: sum(r.get(k) is not None for r in logged) for k in NUTRIENTS},
        unlogged_days=gap,
        coverage="partial" if logged else "missing",
        target_status="not_configured",
        shortfall=None,
    )


def source_status(dal, profile, status):
    feeds = dal.coach_source_syncs(profile.id)

    def source(state, synced):
        return dict(status=state, last_success=synced)

    return dict(
        apple_health=source(*feeds.get("metrics", ("unknown", None))),
        apple_workouts=source(*feeds.get("workouts", ("unknown", None))),
        jefit=source(status["state"], status.get("synced")),
        jefit_routine=source(status.get("routine_state") or "missing", status.get("routine_synced")),
        withings=source("unknown", None),
        wger=source(*feeds.get("wger", ("unknown", None))),
        nutrition_log=source("not_applicable", None),
        active_plan=source("not_applicable", None),
    )


def morning(dal, profile, now, status, switched, rows, runs, meals, derive):
    today = now.date()
    yesterday = today - DAY
    calendar, prescriptions = plan(dal, profile, today - today.weekday() * DAY, switched, only=today)
    adjustment = None
    if not switched and prescriptions:
        advice = build_morning_training_adjustment(
            health_metrics=[r for r in rows if r["date"] < today],
            recent_runs=[r for r in runs if r["workout_date"] < today],
            action_date=today,
            plan_rows=prescriptions,
        )
        if advice:
            adjustment = dict(
                message=advice.message,
                reasons=list(advice.reasons),
                severity=advice.severity,
                should_adjust=advice.should_adjust,
            )
    # The longer guidance and trend lookbacks must not expand coach-state freshness.
    state = derive(
        today,
        _window_rows(rows, today - 34 * DAY, today),
        {"running": runs},
        _jefit_plan_context(today, status),
    )

    # Reuse Telegram's supplemental calculations with yesterday as the cutoff.
    class ClosedDays:
        def get_historical_data(self, start, end):
            return _window_rows(rows, start, min(end, yesterday))

        def get_historical_metrics(self, days):
            return self.get_historical_data(today - days * DAY, yesterday)

    supplemental = DailySummarySupplementalBuilder(
        ClosedDays(),
        profile=DailySummaryRenderProfile.PRODUCTION,
    ).build_lines(yesterday)
    latest_runs = [r for r in runs if today - 6 * DAY <= r["workout_date"] <= today]
    return dict(
        fixed_plan=calendar,
        adaptive_suggestion=adjustment,
        pete_trends=list(supplemental),
        run_observations_7d=len(latest_runs),
        yesterday_nutrition=next((m for m in meals if m["date"] == yesterday), None),
        pete=state,
        overnight=latest_sleep(rows, today, now.tzinfo),
        recent=observed(dal, profile, status, runs, today - 13 * DAY, today),
        rolling=health_window(rows, today - 6 * DAY, today),
        previous=health_window(rows, today - 13 * DAY, today - 7 * DAY, ("weight_kg",)),
        baseline=health_window(rows, today - 27 * DAY, today, ("hr_resting", "hrv_sdnn_ms")),
        yesterday=health_window(rows, yesterday, yesterday, tuple(_METRIC_UNITS)),
        nutrition=nutrition(meals, today - WEEK, yesterday),
    )


def progression(first, second, status):
    # Only compare repeated JEFIT exercise identities in the same approved history.
    if not first[0] or first[0] != second[0]:
        return []
    prior, completed = first[1], second[1]
    labels = exercise_labels(status)
    changes = []
    for key, value in completed.items():
        if key not in prior:
            continue
        before, after = prior[key], value
        changes.append(
            dict(
                exercise=str(labels.get(key, key)),
                prior_best_kg=before["best_weight_kg"],
                best_kg=after["best_weight_kg"],
                prior_best_reps=before["best_reps"],
                best_reps=after["best_reps"],
                prior_n=before["sessions"],
                n=after["sessions"],
            )
        )
    return changes


def weekly(dal, profile, today, status, switched, rows, runs, meals):
    monday = today - today.weekday() * DAY
    upcoming = monday if today == monday else monday + WEEK
    outcomes = dal.coach_reported_strength(profile.id, monday - 2 * WEEK, monday - DAY)

    def week(start):
        end = start + 6 * DAY
        calendar, _ = plan(dal, profile, start, switched)
        actual, progress = observed(dal, profile, status, runs, start, end, with_progress=True)
        return dict(
            start=start,
            end=end,
            current_plan_view=calendar,
            original_plan="unknown",
            recorded=actual,
            by_discipline=comparison(calendar, actual),
            reported_outcomes=[r for r in outcomes if start <= r["scheduled"] <= end],
            recovery=health_window(rows, start, end),
            nutrition=nutrition(meals, start, end),
        ), progress

    prior, first = week(monday - 2 * WEEK)
    completed, second = week(monday - WEEK)
    changes = []
    for old, new in zip(prior["recovery"]["metrics"], completed["recovery"]["metrics"], strict=True):
        delta = new["mean"] - old["mean"] if None not in (old["mean"], new["mean"]) else None
        changes.append(dict(metric=new["metric"], unit=new["unit"], mean_change=delta))
    return dict(
        prior=prior,
        completed=completed,
        recovery_changes=changes,
        progression=progression(first, second, status),
        upcoming=plan(dal, profile, upcoming, switched)[0],
    )


def build_report(dal, profile, goal, kind, derive, *, now=None):
    local = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo(profile.timezone))
    today = local.date()
    switched = switch_for(dal, profile.id) is not None
    status = dal.jefit_status(profile.id)
    start = today - ((90 if switched else 180) if kind == "morning" else 21) * DAY
    reader = ProfileHealthReader(dal, profile, target_date=today, include_sleep_times=True)
    rows = sorted(reader.get_historical_data(start, today), key=lambda r: r["date"])
    runs = local_runs(dal, profile, local, 91 if kind == "morning" else 21)
    meals = dal.coach_nutrition_days(profile.id, today - 21 * DAY, today)
    latest = meals[-1] if meals else None
    result = dict(
        report=kind,
        generated_at=local,
        timezone=profile.timezone,
        local_date=today,
        units=dict(
            calories_est="kcal",
            macros="g",
            distance="km",
            time="s",
            pace="min/km",
            weight="kg",
            volume="kg × reps",
            sleep="min",
            resting_hr="bpm",
            hrv="ms",
            weight_rate="% body weight/week",
        ),
        sources=source_status(dal, profile, status),
        goals=dict(**asdict(goal), goal_weight_kg=profile.goal_weight_kg),
        subjective=dict(status="not_captured", date=None, check_in=None),
        constraints="not_captured",
        fixed_jefit_routine=routine(status),
        latest_logged_day=latest,
        morning=None,
        weekly=None,
    )
    if kind == "morning":
        result[kind] = morning(dal, profile, local, status, switched, rows, runs, meals, derive)
    elif kind == "weekly":
        result[kind] = weekly(dal, profile, today, status, switched, rows, runs, meals)
    else:
        raise ValueError("Unknown report")
    return result
