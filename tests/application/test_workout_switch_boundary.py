"""Only independently proven synthetic sessions may cross the boundary."""

from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

import pytest

from pete_e.application.profile_workouts import ProfileWorkoutReader
from pete_e.domain.profile import UserProfile
from pete_e.domain.workout_switch import WorkoutSwitch
from tests.application.test_profile_workouts import (
    SESSION,
    WINDOW,
    PROOF,
    EVIDENCE,
    ObservedHistory,
)

SWITCH = WorkoutSwitch(41, SESSION.performed_at + timedelta(days=1), WINDOW.timezone)
PROFILE = UserProfile(41, "a", "A")


def test_exact_midnight_and_distinct_overlap():
    after = replace(SESSION, performed_at=SWITCH.boundary, session_ref="after")
    before = replace(SESSION, performed_at=SWITCH.boundary - timedelta(microseconds=1))
    history = ObservedHistory(
        WINDOW,
        replace(EVIDENCE, completed=(before, after)),
        replace(PROOF, final_sessions=frozenset([before.session_ref, "after"])),
    )
    dal = SimpleNamespace(get_workout_switch=lambda _: SWITCH)
    reader = ProfileWorkoutReader(dal, PROFILE, WINDOW.start, WINDOW.cutoff)
    selected, review = reader.selected_history(history)
    assert reader.completed(synthetic=history) == selected
    assert selected.evidence.completed == (after,)
    assert selected.window.start == SWITCH.first_day
    assert review == (before,)
    assert reader.completed().evidence is None
    rolled, held = replace(SWITCH, rolled_back=True).partition(history)
    assert rolled.evidence is None and held == (before, after)
    with pytest.raises(ValueError):
        replace(SWITCH, profile_id=42).partition(history)
    with pytest.raises(ValueError):
        replace(SWITCH, source_zone="UTC").partition(history)


def test_reject_ambiguous_or_non_midnight_and_no_outage_fallback():
    from datetime import datetime, timezone

    for instant, zone in [
        (SWITCH.boundary, "UTC"),
        (datetime(2026, 11, 1, 4, tzinfo=timezone.utc), "America/Havana"),
        (datetime(2026, 1, 1), "UTC"),
    ]:
        with pytest.raises(ValueError):
            WorkoutSwitch(41, instant, zone).first_day

    def forbidden(*args, **kwargs):
        pytest.fail("post-switch Wger read")

    dal = SimpleNamespace(
        get_workout_switch=lambda _: SWITCH,
        get_strength_facts_for_profile=forbidden,
        get_strength_history_for_profile=forbidden,
    )
    reader = ProfileWorkoutReader(dal, PROFILE, SWITCH.first_day, WINDOW.cutoff)
    assert reader.strength()["status"] == "unavailable"
    assert reader.daily() == []
    assert reader.completed().evidence is None
