from datetime import date

import pytest

from pete_e.domain.strength_difficulty import next_cap, nondeclining_count


def facts(**changes):
    return dict(
        strength_history_days=365,
        completed_occurrences=24,
        completion_ratio=0.75,
        nondeclining_exercise_count=3,
        days_since_last_unlock=56,
        completed_occurrences_at_current_cap=8,
        **changes,
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("strength_history_days", 364),
        ("completed_occurrences", 23),
        ("completion_ratio", 0.749),
        ("nondeclining_exercise_count", 2),
    ],
)
def test_first_unlock_requires_every_existing_threshold(field, value):
    eligible = facts()
    assert next_cap(2, eligible) == 3
    eligible[field] = value
    assert next_cap(2, eligible) == 2


@pytest.mark.parametrize(
    "field,value",
    [
        ("days_since_last_unlock", 55),
        ("completed_occurrences_at_current_cap", 7),
        ("completion_ratio", 0.749),
    ],
)
def test_later_unlock_requires_every_threshold_and_never_exceeds_ten(field, value):
    eligible = facts()
    assert next_cap(3, eligible) == 4
    assert next_cap(10, eligible) == 10
    eligible[field] = value
    assert next_cap(3, eligible) == 3


def test_non_declining_groups_days_without_inventing_unknown_load():
    rows = [
        dict(exercise_id=73, date=date(2026, 5, day), weight_kg=weight, reps=reps)
        for day, weight, reps in [(1, 100, 5), (1, 100, 5), (2, 100, 10)]
    ]
    assert nondeclining_count(rows) == 1
    rows[-1]["reps"] = 9
    assert nondeclining_count(rows) == 0
    for row in rows:
        row["weight_kg"] = 0
    rows[-1]["reps"] = 10
    assert nondeclining_count(rows) == 1
    rows[0]["weight_kg"] = None
    with pytest.raises(ValueError, match="Unknown load"):
        nondeclining_count(rows)
