"""Calendar prescriptions, suggestions and source-owned observations stay separate."""

import re
from collections import defaultdict
from pete_e.domain.coach_calendar import exercises as exercise_targets
from datetime import timedelta, timezone
from zoneinfo import ZoneInfo

from pete_e.application.plan_read_model import PlanReadModel
from pete_e.application.profile_running import ProfileRunningReader
from pete_e.application.profile_workouts import ProfileWorkoutReader
from pete_e.domain import schedule_rules
from pete_e.domain.morning_coach import _normalise_plan_items, _is_run, _is_strength
from pete_e.domain.weekly_plan_presentation import normalize_weekly_plan_row


def prescription(row):
    (item,) = _normalise_plan_items([row], default_day=row["workout_date"].isoweekday())
    session = normalize_weekly_plan_row(
        row,
        source_position=0,
        workout_display_order=schedule_rules.workout_display_order,
        stretch_session_type=schedule_rules.STRETCH_SESSION_TYPE,
    )
    intent = (item.details or {}).get("session_type")
    if item.exercise_id == schedule_rules.BLAZE_ID:
        discipline = "hiit"
    elif intent == schedule_rules.STRETCH_SESSION_TYPE:
        discipline = "mobility"
    elif _is_run(item):
        discipline = "running"
    elif _is_strength(item):
        discipline = "strength"
    else:
        discipline = "other"
    return dict(
        date=row["workout_date"],
        time=str(row["scheduled_time"]) if row.get("scheduled_time") else None,
        discipline=discipline,
        intent=intent or discipline,
        name=item.name,
        targets=list(session.details) if session else [],
        sets=item.sets,
        reps=item.reps,
        kg=item.target_weight_kg,
        optional=bool(row.get("optional")),
    )


def dated_runs(day):
    """Use only confirmed, unsubstituted running sessions, never routine order."""
    if day["status"] != "scheduled":
        return []
    return [
        session
        for session in day["sessions"]
        if not session["substitution"]
        and session["exercises"]
        and all(
            (e["name"] or "").strip().casefold() in {"running", "treadmill running", "run"}
            for e in session["exercises"]
        )
    ]


def plan(dal, profile, monday, switched, *, only=None):
    # This wire field represents Pete's plan only. The dated JEFIT field
    # remains authoritative even if the routine is stale or unmapped.
    if switched:
        return dict(
            start=only or monday,
            end=only or monday + timedelta(days=6),
            status="missing",
            cycle_week=None,
            source="active_plan",
            items=[],
        ), []
    # An absent plan/week is not evidence of rest. The preview applies Pete's
    # source cutover and includes only the exact profile's active plan.
    reference = dal.get_plan_week_reference_for_profile(profile.id, monday)
    rows = (
        PlanReadModel(dal).plan_for_week(monday, profile_id=profile.id)["rows"] if reference else []
    )
    if only:
        rows = [r for r in rows if r["workout_date"] == only]
    items = [prescription(row) for row in rows]
    status = "missing"
    if reference:
        status = "scheduled" if items else "rest"
    return dict(
        start=only or monday,
        end=only or monday + timedelta(days=6),
        status=status,
        cycle_week=reference["week_number"] if reference else None,
        source="active_plan",
        items=items,
    ), rows


def routine(status):
    """Routine order and week numbers are not a dated calendar."""
    current = status.get("routine") if status.get("routine_state") == "current" else None
    if not current:
        return None
    days = []
    for day in current["days"]:
        days.append(
            dict(
                name=day.get("name") or None,
                week=day.get("week"),
                rest=bool(day["rest"]) if day.get("rest") is not None else None,
                exercises=exercise_targets(day),
                day_id=str(day["id"]),
            )
        )
    return dict(name=current["name"], calendar="see_dated_schedule", days=days)


def local_runs(dal, profile, now, days):
    # Apple stores UTC-naive timestamps. Pad the SQL date range at both ends,
    # then select by local instant, retaining distinct same-day UUIDs.
    today = now.date()
    rows = ProfileRunningReader(dal, profile).get_recent_running_workouts(
        days=days + 2,
        end_date=today + timedelta(days=1),
    )
    unique = {}
    for row in rows:
        stamp = row["start_time"]
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        stamp = stamp.astimezone(ZoneInfo(profile.timezone))
        finished = stamp.astimezone(timezone.utc) + timedelta(seconds=float(row["duration_sec"]))
        if today - timedelta(days=days) < stamp.date() <= today and finished <= now.astimezone(
            timezone.utc
        ):
            unique[row["workout_id"]] = dict(row, workout_date=stamp.date(), start_time=stamp)
    return sorted(unique.values(), key=lambda r: r["start_time"], reverse=True)


def exercise_labels(status):
    labels = {}
    if status.get("routine_state") == "current":
        for day in (status.get("routine") or {}).get("days", []):
            for e in day["exercises"]:
                if e.get("exercise_id") and e.get("name"):
                    labels[e["exercise_id"]] = e["name"]
    return labels


def strength_sessions(facts, status):
    labels = exercise_labels(status)
    groups = defaultdict(dict)
    for row in facts["workouts"]:
        source = row.get("source", "wger")
        # Wger repetition facts are exercise-days, not session IDs.
        ref = row.get("session_ref") or row.get("session_id")
        key = (source, row["workout_date"], ref)
        groups[key][row["exercise_id"]] = row
    result = []
    for (source, day, ref), exercises in groups.items():
        lifts = []
        for exercise_id, row in exercises.items():
            duration = [
                o["duration_seconds"]
                for o in row.get("observations", [])
                if o["duration_seconds"] is not None
            ]
            timed = row.get("classification") in {"duration", "cardio"}
            lifts.append(
                dict(
                    name=str(labels.get(exercise_id, exercise_id))
                    if source == "jefit"
                    else str(exercise_id),
                    sets=row["sets"],
                    reps=None if timed else row["reps"],
                    seconds=sum(duration) if duration else None,
                    top_kg=row.get("top_weight_kg"),
                    volume_kg=row.get("volume_kg"),
                    load_status=row.get("load_status", "unknown"),
                )
            )
        result.append(
            dict(
                date=day,
                source=source,
                grouping="session" if ref else "exercise_day",
                exercises=lifts,
            )
        )
    return sorted(result, key=lambda s: s["date"], reverse=True)


def observed(dal, profile, status, runs, start, end, *, with_progress=False):
    facts = ProfileWorkoutReader(dal, profile, start, end).strength(match_sets=with_progress)
    strength = strength_sessions(facts, status)
    running = [
        dict(
            date=r["workout_date"],
            start=r["start_time"],
            km=float(r["total_distance_km"]),
            seconds=float(r["duration_sec"]),
            pace_min_km=r.get("pace_min_per_km"),
            avg_hr_bpm=r.get("avg_hr"),
        )
        for r in runs
        if start <= r["workout_date"] <= end
    ]
    loads = [e["volume_kg"] for s in strength for e in s["exercises"]]
    other = dal.coach_other_workouts(profile.id, profile.timezone, start, end)
    for item in other:
        activity = re.sub("[^a-z]", "", item["activity"].lower())
        if activity in {"hiit", "highintensityintervaltraining"}:
            item["discipline"] = "hiit"
        elif activity in {"flexibility", "stretching", "mobility"}:
            item["discipline"] = "mobility"
        else:
            item["discipline"] = "other"
    result = dict(
        start=start,
        end=end,
        running=running,
        strength=strength,
        apple_other=other,
        strength_load_status=facts["load_status"],
        run_n=len(running),
        running_status="partial" if running else "missing",
        strength_status=facts["status"],
        run_km=sum(r["km"] for r in running) if running else None,
        run_seconds=sum(r["seconds"] for r in running) if running else None,
        strength_sets=sum(e["sets"] for s in strength for e in s["exercises"])
        if strength
        else None,
        volume_kg=sum(loads) if loads and None not in loads else None,
        known_load_groups=sum(v is not None for v in loads),
        exercise_groups=len(loads),
    )

    if with_progress:
        return result, (facts.get("connection_id"), matched_sets(facts["workouts"]))
    return result


def comparison(calendar, actual):
    """Day + discipline counts are the safest common planned grouping."""
    rows = []
    for sport in ("running", "strength", "hiit", "mobility", "other"):
        selected = [i for i in calendar["items"] if i["discipline"] == sport]
        count = len({(i["date"], i["time"]) for i in selected})
        recorded = sum(item["discipline"] == sport for item in actual["apple_other"]) or None
        if sport == "running":
            recorded = len(actual["running"]) or None
        if (
            sport == "strength"
            and actual["strength"]
            and all(s["grouping"] == "session" for s in actual["strength"])
        ):
            recorded = len(actual["strength"])
        rows.append(
            dict(
                discipline=sport,
                planned_slots=count
                if count or calendar["status"] in {"rest", "scheduled"}
                else None,
                recorded_sessions=recorded,
                adherence="unknown",
            )
        )
    return rows


def matched_sets(rows):
    groups = defaultdict(list)
    for row in rows:
        if row.get("source") != "jefit":
            continue
        for obs in row["observations"]:
            if (
                obs["kind"] == "weight_and_reps"
                and obs["type"] in {"default", "normal", "work", "working"}
                and obs["reps"]
                and obs["weight_kg"] is not None
            ):
                key = (row["exercise_id"], obs["type"], obs["side"], obs["reps"])
                groups[key].append(obs["weight_kg"])
    return groups
