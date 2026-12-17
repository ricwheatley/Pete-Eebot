from datetime import date

import pytest

from pete_e.domain.strength_facts import nondeclining_count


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
