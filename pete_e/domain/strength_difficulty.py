"""Existing unlock thresholds applied to explicit reported completion inputs."""

from collections import defaultdict


def next_cap(cap, facts):
    if cap < 3:
        return (
            3
            if (
                facts["strength_history_days"] >= 365
                and facts["completed_occurrences"] >= 24
                and facts["completion_ratio"] >= 0.75
                and facts["nondeclining_exercise_count"] >= 3
            )
            else cap
        )
    if cap < 10 and (
        facts["days_since_last_unlock"] >= 56
        and facts["completed_occurrences_at_current_cap"] >= 8
        and facts["completion_ratio"] >= 0.75
    ):
        return cap + 1
    return cap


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
