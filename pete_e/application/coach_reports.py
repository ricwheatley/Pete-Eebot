"""Read-only report composition. No command targets, sync jobs, voice or delivery."""

from contextlib import nullcontext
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
from pete_e.application.coach_sessions import (
    comparison,
    dated_runs,
    exercise_labels,
    local_runs,
    observed,
    plan,
    routine,
)
from pete_e.application.daily_summary import (
    DailySummaryRenderProfile,
    DailySummarySupplementalBuilder,
)
from pete_e.application.nutrition_service import _window_summary
from pete_e.application.profile_health import ProfileHealthReader
from pete_e.domain.morning_coach import build_morning_training_adjustment
from pete_e.domain.workout_switch import switch_for
from pete_e.application.dated_training import training_calendar
from pete_e.application.coach_quality import (
    confidence,
    inputs,
    latest as last_event,
    sleep_quality,
    source_status,
)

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


def targets(events, day):
    valid = [e for e in events if e["kind"] == "targets" and e["effective"] <= day.isoformat()]
    return max(reversed(valid), key=lambda e: e["effective"], default={})


def nutrition(days, start, end, events):
    logged = [r for r in days if start <= r["date"] <= end and r["meals_logged"]]
    summary = _window_summary(logged)
    gap = (end - start).days + 1 - len(logged)
    comparisons = []
    complete_days = []
    for offset in range((end - start).days + 1):
        day = start + offset * DAY
        row = next((r for r in logged if r["date"] == day), None)
        marker = last_event(events, "complete", day)
        complete = bool(
            row
            and marker.get("complete")
            and marker["recorded"] >= row["last_logged"]
            and marker.get("snapshot", {}).get("meals_logged") == row["meals_logged"]
        )
        if complete:
            complete_days.append(day)
        approved = targets(events, day)
        for metric, (low, high) in approved.get("ranges", {}).items():
            value = float(row[metric]) if row and row.get(metric) is not None else None
            state = "unknown"
            if complete and value is not None:
                state = "below" if value < low else ("above" if value > high else "within")
            comparisons.append(
                dict(
                    date=day,
                    effective=approved["effective"],
                    metric=metric,
                    low=low,
                    high=high,
                    observed=value,
                    status=state,
                )
            )
    energy = [c for c in comparisons if c["metric"] == "calories_est" and c["status"] != "unknown"]
    return dict(
        complete_dates=complete_days,
        comparisons=comparisons,
        start=start,
        end=end,
        logged_day_averages=summary,
        logged_dates=[r["date"] for r in logged],
        observations={k: sum(r.get(k) is not None for r in logged) for k in NUTRIENTS},
        unlogged_days=gap,
        coverage="complete"
        if not gap and len(complete_days) == len(logged)
        else ("partial" if logged else "missing"),
        target_status="approved" if comparisons else "not_configured",
        shortfall=round(sum(max(0, c["low"] - c["observed"]) for c in energy), 2)
        if len(energy) == (end - start).days + 1
        else None,
    )


def morning(dal, profile, now, status, switched, rows, runs, meals, derive, events, day):
    today = now.date()
    yesterday = today - DAY
    calendar, prescriptions = plan(
        dal, profile, today - today.weekday() * DAY, switched, only=today
    )
    adjustment = None
    if switched:
        # Preserve recovery and load safeguards without importing Pete targets.
        prescriptions = [dict(exercise_name="Running", is_cardio=True) for _ in dated_runs(day)]
    if prescriptions:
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
        nutrition=nutrition(meals, today - WEEK, yesterday, events),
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
                exercise=str(labels.get(key[0], key[0])),
                set_type=key[1],
                side=key[2],
                reps=key[3],
                prior_best_kg=max(before),
                best_kg=max(after),
                prior_n=len(before),
                n=len(after),
            )
        )
    return changes


def weekly(dal, profile, today, status, switched, rows, runs, meals, events, schedule):
    monday = today - today.weekday() * DAY
    upcoming = monday if today == monday else monday + WEEK
    outcomes = dal.coach_reported_strength(profile.id, monday - 2 * WEEK, monday - DAY)

    def week(start):
        end = start + 6 * DAY
        calendar, _ = plan(dal, profile, start, switched)
        actual, progress = observed(dal, profile, status, runs, start, end, with_progress=True)
        dated = schedule.week(start)
        counts = comparison(calendar, actual)
        if switched:
            runs_planned = sum(len(dated_runs(d)) for d in dated)
            # An approved free-text replacement does not identify a discipline.
            sessions = [s for d in dated for s in d["sessions"]]
            classified = [s for s in sessions if not s["substitution"]]
            complete = len(classified) == len(sessions) and all(
                d["status"] != "unknown" for d in dated
            )
            for row in counts:
                if row["discipline"] == "running":
                    row["planned_slots"] = runs_planned if complete or runs_planned else None
                elif row["discipline"] == "strength":
                    lifts = len(classified) - runs_planned
                    row["planned_slots"] = lifts if complete or lifts else None
        return dict(
            jefit=dated,
            start=start,
            end=end,
            current_plan_view=calendar,
            original_plan="unknown",
            recorded=actual,
            by_discipline=counts,
            reported_outcomes=[r for r in outcomes if start <= r["scheduled"] <= end],
            recovery=health_window(rows, start, end),
            nutrition=nutrition(meals, start, end, events),
        ), progress

    prior, first = week(monday - 2 * WEEK)
    completed, second = week(monday - WEEK)
    changes = []
    for old, new in zip(
        prior["recovery"]["metrics"], completed["recovery"]["metrics"], strict=True
    ):
        delta = new["mean"] - old["mean"] if None not in (old["mean"], new["mean"]) else None
        changes.append(dict(metric=new["metric"], unit=new["unit"], mean_change=delta))
    return dict(
        prior=prior,
        completed=completed,
        recovery_changes=changes,
        progression=progression(first, second, status),
        longer_trends=[
            health_window(rows, monday - 56 * DAY, monday - 29 * DAY),
            health_window(rows, monday - 28 * DAY, monday - DAY),
        ],
        upcoming_jefit=schedule.week(upcoming),
        upcoming=plan(dal, profile, upcoming, switched)[0],
    )


def build_report(dal, profile, goal, kind, derive, *, now=None):
    snapshot = getattr(dal, "coach_snapshot", None)
    with snapshot() if snapshot else nullcontext(dal) as reader:
        return _compose(reader, profile, goal, kind, derive, now)


def _compose(dal, profile, goal, kind, derive, now):
    local = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo(profile.timezone))
    today = local.date()
    switch = switch_for(dal, profile.id)
    switched = switch is not None
    status, schedule, events = training_calendar(dal, profile, switch, local)
    start = today - ((90 if switched else 180) if kind == "morning" else 63) * DAY
    reader = ProfileHealthReader(dal, profile, target_date=today, include_sleep_times=True)
    rows = sorted(reader.get_historical_data(start, today), key=lambda r: r["date"])
    runs = local_runs(dal, profile, local, 91 if kind == "morning" else 21)
    meals = dal.coach_nutrition_days(profile.id, today - 21 * DAY, today)
    latest = meals[-1] if meals else None
    check, restrictions, benchmarks = inputs(events, today)
    next_seven = []
    calendars = {}
    for day in schedule.week(today):
        when = day["date"]
        monday = when - when.weekday() * DAY
        if monday not in calendars:
            calendars[monday] = plan(dal, profile, monday, switched)[0]
        calendar = calendars[monday]
        items = [i for i in calendar["items"] if i["date"] == when]
        state = calendar["status"]
        if state == "scheduled" and not items:
            state = "rest"
        next_seven.append(dict(date=when, plan_status=state, items=items, jefit=day))
    active = targets(events, today)
    result = dict(
        next_seven=next_seven,
        current_targets=[
            dict(metric=k, low=v[0], high=v[1], effective=active["effective"])
            for k, v in active.get("ranges", {}).items()
        ],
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
        sources=source_status(dal, profile, status, rows, latest, local, events),
        goals=dict(
            priority=last_event(events, "priority").get("priority"),
            benchmarks=benchmarks,
            **asdict(goal),
            goal_weight_kg=profile.goal_weight_kg,
        ),
        subjective=check,
        constraints=restrictions,
        fixed_jefit_routine=routine(status),
        latest_logged_day=latest,
        morning=None,
        weekly=None,
    )
    if kind == "morning":
        result[kind] = morning(
            dal,
            profile,
            local,
            status,
            switched,
            rows,
            runs,
            meals,
            derive,
            events,
            next_seven[0]["jefit"],
        )
    elif kind == "weekly":
        result[kind] = weekly(
            dal, profile, today, status, switched, rows, runs, meals, events, schedule
        )
    else:
        raise ValueError("Unknown report")
    night = (
        result["morning"]["overnight"]
        if kind == "morning"
        else latest_sleep(rows, today, local.tzinfo)
    )
    result["sleep_delivery"] = sleep_quality(
        night, events, local, result["sources"]["apple_health"]
    )
    result["decision_confidence"] = confidence(result, status, switched)
    if kind == "morning" and (switched or result["decision_confidence"]["withhold_intensity"]):
        result["morning"]["adaptive_suggestion"] = None
    return result
