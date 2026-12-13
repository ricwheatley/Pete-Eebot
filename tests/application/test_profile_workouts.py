"""Synthetic finality, identity, revision, unit and coverage proofs only."""

from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Decimal
import json
from types import SimpleNamespace
from uuid import UUID

import pytest

from pete_e.application.profile_workouts import ProfileWorkoutReader
from pete_e.domain.command_target import CommandTarget, target_scope
from pete_e.domain.coordinator_evidence import project
from pete_e.domain.profile import UserProfile
from pete_e.domain.workout_evidence import (
    CompletedWorkout,
    HistoryProof,
    HistoryWindow,
    ObservedHistory,
    ObservedSet,
    WorkoutEvidence,
)
from tests.application.test_plan_generation_context import (
    GENERATION_DATE,
    LegacyPlanGenerationContextAssembler,
    PersistedProfileSource,
    ReadOnlyDataSource,
    _settings,
)

WINDOW = HistoryWindow(41, "Europe/London", date(2026, 8, 24), date(2026, 9, 6))
SOURCE = UUID(int=1)
REVISION = UUID(int=2)
PROOF = HistoryProof(WINDOW, SOURCE, REVISION, frozenset({"901/31"}), True, True)
SET = ObservedSet(
    "u_007",
    "weight_and_reps",
    6,
    ObservedSet.kilograms(Decimal("100.5")),
    None,
    "41",
    "51",
    "default",
    "left",
)
SESSION = CompletedWorkout(
    41,
    SOURCE,
    REVISION,
    "901/31",
    datetime(2026, 8, 23, 23, tzinfo=timezone.utc),
    (SET,),
)
EVIDENCE = WorkoutEvidence(41, SOURCE, REVISION, "complete", (), (SESSION,))


def observed(*sets):
    workout = replace(SESSION, sets=sets)
    return ObservedHistory(
        WINDOW, replace(EVIDENCE, completed=(workout, workout)), PROOF
    )


def test_duplicate_keys_unilateral_and_timed_records():
    zero = replace(SET, set_ref="52", weight_kg=Decimal(0), set_type="warm-up")
    drop = replace(
        SET,
        set_ref="53",
        reps=4,
        weight_kg=ObservedSet.kilograms(Decimal(75)),
        set_type="drop",
    )
    failure = replace(SET, set_ref="54", reps=0, set_type="failure")
    hold = replace(
        SET, log_ref="42", kind="duration", duration_seconds=Decimal(30), reps=None
    )
    mixed = replace(
        hold,
        log_ref="43",
        kind="reps_and_duration",
        reps=5,
        duration_seconds=Decimal(40),
    )
    history = observed(SET, SET, zero, drop, failure, hold, hold, mixed)
    report = history.report()
    assert report["workout_count"] == 1 and report["set_count"] == 6
    assert Decimal(report["volume_kg_reps"]) == Decimal("903") * Decimal("0.45359237")
    assert report["duration_seconds"] == "70"
    assert history.evidence.completed[0].sets == (SET, zero, drop, failure, hold, mixed)
    assert observed(zero).report()["volume_kg_reps"] == "0"
    assert observed(hold).report()["volume_kg_reps"] is None
    unknown = replace(SET, kind="reps", weight_kg=None, log_ref="44")
    assert observed(SET, unknown).report()["volume_kg_reps"] is None
    assert (
        observed(SET, replace(SET, side="right", log_ref="45")).report()["set_count"]
        == 2
    )
    with pytest.raises(ValueError, match="Conflicting set"):
        observed(SET, replace(SET, reps=7))
    with pytest.raises(ValueError, match="Conflicting session"):
        ObservedHistory(
            WINDOW,
            replace(EVIDENCE, completed=(SESSION, replace(SESSION, sets=(drop,)))),
            PROOF,
        )


@pytest.mark.parametrize(
    "proof",
    [
        None,
        replace(PROOF, fresh=False),
        replace(PROOF, units_verified=False),
        replace(PROOF, connection_id=REVISION),
        replace(PROOF, current_revision=SOURCE),
        replace(PROOF, final_sessions=frozenset()),
        replace(PROOF, window=replace(WINDOW, profile_id=42)),
    ],
)
def test_missing_or_unrelated_proofs_fail_closed(proof):
    with pytest.raises(ValueError):
        ObservedHistory(WINDOW, EVIDENCE, proof)


@pytest.mark.parametrize(
    "workout",
    [
        replace(SESSION, profile_id=42),
        replace(SESSION, connection_id=REVISION),
        replace(SESSION, revision=SOURCE),
        replace(SESSION, performed_at=datetime(2026, 9, 6)),
        replace(SESSION, performed_at=datetime(2026, 9, 6, 23, tzinfo=timezone.utc)),
    ],
)
def test_every_session_must_match_selection_and_local_window(workout):
    with pytest.raises(ValueError):
        ObservedHistory(WINDOW, replace(EVIDENCE, completed=(workout,)), PROOF)


def test_empty_is_distinct_from_attempt_or_omission():
    empty = replace(EVIDENCE, completed=())
    proof = replace(PROOF, final_sessions=frozenset())
    assert ObservedHistory(WINDOW, empty, proof).report()["status"] == "empty"
    for attempt in (
        replace(empty, coverage="empty"),
        replace(empty, omissions=("cache",)),
    ):
        with pytest.raises(ValueError):
            ObservedHistory(WINDOW, attempt, proof)


def test_snapshot_version_scope_and_no_additive_activity():
    source = ReadOnlyDataSource()
    source.running[0].update(duration_sec=120, source="dropbox")
    source.health[0].update(exercise_minutes=2, source="apple")
    snapshot = LegacyPlanGenerationContextAssembler(
        data_source=source,
        settings_source=_settings(),
        profile_source=PersistedProfileSource(),
    ).assemble(generation_date=GENERATION_DATE)
    old = replace(snapshot, observed_history=None)
    assert (
        old.diagnostics()["version"] == 1 and "completed_history" not in old.serialize()
    )
    assert snapshot.diagnostics()["version"] == 2
    assert snapshot.observed_history == ObservedHistory(WINDOW)
    assert snapshot.diagnostics()["sources"]["completed_history"] == {
        "source": "jefit",
        "status": "unavailable",
        "reason": "verification_required",
        "freshness": "unknown",
        "coverage": "unknown",
        "workout_count": None,
        "start": "2026-08-24",
        "cutoff": "2026-09-06",
        "timezone": "Europe/London",
    }
    cardio = replace(
        SET,
        kind="cardio",
        reps=None,
        weight_kg=None,
        duration_seconds=Decimal(120),
        log_ref="45",
    )
    synthetic = replace(snapshot, observed_history=observed(SET, cardio))
    assert len({c.snapshot_id for c in (old, snapshot, synthetic)}) == 3
    assert "u_007" in synthetic.serialize() and "u_007" not in json.dumps(
        synthetic.diagnostics()
    )
    assert (
        project(synthetic).summary["run_minutes"]
        == project(old).summary["run_minutes"]
        == 2
    )
    assert project(synthetic).weekly_load is None
    assert synthetic.training_maxes == old.training_maxes
    with pytest.raises(ValueError, match="snapshot scope"):
        replace(synthetic, generation_date=date(2026, 9, 8))
    with pytest.raises(ValueError, match="snapshot scope"):
        replace(synthetic, athlete_ref=replace(snapshot.athlete_ref, profile_id=42))


def test_retained_command_denies_other_profile_and_binding():
    profile = UserProfile(41, "alice", "Alice")
    target = CommandTarget(
        "command",
        41,
        {},
        "preview",
        {},
        profile.timezone,
        GENERATION_DATE,
        {"wger": "one"},
        (),
    )
    calls = []

    def facts(owner, **dates):
        calls.append(owner)
        return dict(
            profile_id=owner,
            timezone=profile.timezone,
            connection_id="two",
            status="available",
            load_status="available",
            workouts=[{"reps": 6}],
            **dates,
        )

    dal = SimpleNamespace(get_strength_facts_for_profile=facts)
    with target_scope(target):
        wrong = ProfileWorkoutReader(
            dal, replace(profile, id=42), WINDOW.start, WINDOW.cutoff
        )
        with pytest.raises(ValueError):
            wrong.completed()
        assert wrong.strength()["status"] == "unavailable" and not calls
        reader = ProfileWorkoutReader(dal, profile, WINDOW.start, WINDOW.cutoff)
        assert reader.strength()["status"] == "unavailable" and calls == [41]


@pytest.mark.parametrize(
    "change",
    [
        {"set_ref": ""},
        {"weight_kg": Decimal("NaN")},
        {"weight_kg": Decimal("-1")},
        {"reps": True},
        {"reps": -1},
        {"kind": "unknown"},
        {"duration_seconds": Decimal(30)},
    ],
)
def test_invalid_measurements_and_missing_identity_never_contribute(change):
    with pytest.raises(ValueError):
        replace(SET, **change)


def test_invalid_scope_and_inconsistent_load_cannot_publish():
    with pytest.raises(ValueError):
        replace(WINDOW, profile_id=0)
    profile = UserProfile(41, "alice", "Alice")

    def facts(owner, **dates):
        return dict(
            profile_id=owner,
            timezone=profile.timezone,
            connection_id="one",
            status="stale",
            load_status="available",
            workouts=[{"reps": 6}],
            **dates,
        )

    dal = SimpleNamespace(get_strength_facts_for_profile=facts)
    reader = ProfileWorkoutReader(dal, profile, WINDOW.start, WINDOW.cutoff)
    assert reader.strength()["status"] == "unavailable"
    day = dict(
        date=WINDOW.start,
        profile_id=41,
        timezone=profile.timezone,
        connection_id="one",
        strength_volume_kg=2,
        strength_status="available",
    )
    dal.get_strength_history_for_profile = lambda *a, **kw: [day, day]
    with pytest.raises(ValueError):
        reader.daily()
