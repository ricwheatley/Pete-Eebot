"""Narrow repetition facts, after source selection; never prescription linkage."""

from collections import defaultdict
from dataclasses import replace
from datetime import datetime, timedelta, timezone


def evidence_status(evidence, *, now=None):
    status = evidence.status
    if status == "unavailable":
        return status
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=7)
    if any(day["observed_at"] < cutoff for day in evidence.days):
        return "stale"
    return status


def repetition_facts(evidence, *, now=None):
    """Retain unknown load and omissions; zero is only known external kg."""
    status = evidence_status(evidence, now=now)
    groups = defaultdict(list)
    outcomes = []
    # Unavailable/stale selections are not published as current observations.
    if status not in {"unavailable", "stale"}:
        for row in evidence.rows:
            if not row.get("omission_reason"):
                if row.get("performance"):
                    outcomes.append(dict(row))
                if row.get("duration_seconds") is None:
                    groups[(row["date"], row["exercise_id"])].append(row)
    durations = [
        float(row["duration_seconds"])
        for row in outcomes
        if row.get("duration_seconds") is not None
    ]
    workouts = []
    for (day, exercise_id), rows in sorted(groups.items(), reverse=True):
        known = all(row["weight_kg"] is not None for row in rows)
        weights = [
            float(row["weight_kg"]) for row in rows if row["weight_kg"] is not None
        ]
        rirs = [float(row["rir"]) for row in rows if row["rir"] is not None]
        workouts.append(
            dict(
                workout_date=day,
                exercise_id=exercise_id,
                sets=len(rows),
                reps=sum(row["reps"] for row in rows),
                volume_kg=round(
                    sum(float(row["weight_kg"]) * row["reps"] for row in rows), 1
                )
                if known
                else None,
                top_weight_kg=max(weights) if weights else None,
                avg_rir=round(sum(rirs) / len(rirs), 1) if rirs else None,
                load_status="known" if known else "unknown",
            )
        )
    load_status = (
        "available"
        if status == "available" and all(w["load_status"] == "known" for w in workouts)
        else status
    )
    if status == "available" and any(w["load_status"] == "unknown" for w in workouts):
        load_status = "partial"
    return dict(
        status=status,
        load_status=load_status,
        workouts=workouts,
        performance_outcomes=outcomes,
        observed_duration_seconds=sum(durations) if durations else None,
        workload_kg=sum(w["volume_kg"] for w in workouts)
        if load_status == "available"
        else None,
        profile_id=evidence.binding.profile_id,
        connection_id=str(evidence.binding.id),
        installation_id=str(evidence.binding.installation_id),
        account_id=evidence.binding.account_id,
        timezone=evidence.binding.timezone_name,
        start_date=evidence.start_date,
        end_date=evidence.end_date,
        coverage=[dict(day) for day in evidence.days],
        omissions=[dict(row) for row in evidence.rows if row.get("omission_reason")],
    )


def daily_strength_history(evidence, *, now=None):
    """Assess each day separately so a long report cannot hide valid recent days."""
    result = []
    for day in evidence.days:
        scoped = replace(
            evidence,
            start_date=day["date"],
            end_date=day["date"],
            days=(day,),
            rows=tuple(row for row in evidence.rows if row["date"] == day["date"]),
        )
        facts = repetition_facts(scoped, now=now)
        result.append(
            dict(
                date=day["date"],
                profile_id=facts["profile_id"],
                timezone=facts["timezone"],
                strength_volume_kg=facts["workload_kg"],
                strength_status=facts["load_status"],
                connection_id=facts["connection_id"],
            )
        )
    return result


def muscle_volume(rows, muscles, *, planned=False):
    """The same primary=1, secondary=0.5 projection for plans and actuals.

    Each exercise/muscle occurs once. Unknown loads remain unknown, including
    in mixed known/unknown groups. This is external-load volume, not body work.
    """
    values = defaultdict(list)
    for row in rows:
        exercise = row["exercise_id"]
        for muscle, factor in muscles.get(exercise, {}).items():
            weight = row.get("target_weight_kg" if planned else "weight_kg")
            reps = row.get("reps")
            sets = row.get("sets") if planned else 1
            if planned and sets:
                from pete_e.domain.performance_display import sides

                sets *= len(sides((row.get("details") or {}).get("performance", {})))
            value = (
                None
                if weight is None or reps is None or sets is None
                else float(weight) * reps * sets * factor
            )
            values[muscle].append(value)
    key = "target_volume_kg" if planned else "actual_volume_kg"
    return [
        dict(
            muscle_id=muscle, **{key: sum(v) if all(x is not None for x in v) else None}
        )
        for muscle, v in sorted(values.items())
    ]


def nondeclining_count(rows):
    """Same first/last exercise-day comparison; unknown load is ineligible."""
    days = defaultdict(lambda: [0, 0.0])
    for row in rows:
        if row["weight_kg"] is None:
            raise ValueError("Unknown load cannot establish non-declining performance")
        values = days[(row["exercise_id"], row["date"])]
        values[0] += row["reps"]
        values[1] += float(row["weight_kg"]) * row["reps"]
    exercises = defaultdict(list)
    for (exercise, day), values in sorted(days.items()):
        exercises[exercise].append(values)
    count = 0
    for values in exercises.values():
        if len(values) < 2:
            continue
        first, last = values[0], values[-1]
        index = 1 if max(first[1], last[1]) > 0 else 0
        count += last[index] >= first[index]
    return count
