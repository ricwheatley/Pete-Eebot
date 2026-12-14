from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

from pete_e.application.profile_strength import ProfileStrengthReader
from pete_e.domain.strength_facts import (
    daily_strength_history,
    muscle_volume,
    repetition_facts,
)
from pete_e.domain.unified_load_coordinator import ContextAssembler
from pete_e.domain.wger_workouts import WgerLiftEvidence


def evidence():
    day = date(2026, 9, 1)
    return WgerLiftEvidence(
        SimpleNamespace(
            profile_id=1,
            id="source",
            installation_id="installation",
            account_id="1",
            timezone_name="UTC",
        ),
        day,
        day,
        (73,),
        (dict(date=day, exercise_id=73, reps=5, weight_kg=None, rir=None),),
        (
            dict(
                date=day,
                complete=True,
                invalidated=False,
                observed_at=datetime.now(timezone.utc),
            ),
        ),
    )


def test_unknown_and_measured_zero_are_distinct_through_daily_history():
    source = evidence()
    assert repetition_facts(source)["workload_kg"] is None
    assert daily_strength_history(source)[0]["strength_status"] == "partial"
    zero = replace(source, rows=({**source.rows[0], "weight_kg": 0},))
    assert repetition_facts(zero)["workload_kg"] == 0
    assert daily_strength_history(zero)[0]["strength_volume_kg"] == 0
    empty = replace(source, rows=())
    assert daily_strength_history(empty)[0]["strength_volume_kg"] is None
    assert daily_strength_history(empty)[0]["strength_status"] == "empty"


def test_daily_freshness_and_catalog_drift_never_publish_current_volume():
    source = evidence()
    now = datetime.now(timezone.utc) + timedelta(days=8)
    assert daily_strength_history(source, now=now)[0]["strength_status"] == "stale"
    drift = replace(source, rows=({**source.rows[0], "catalog_matches": False},))
    assert repetition_facts(drift)["status"] == "unavailable"


def test_muscle_projection_preserves_unknowns_and_counts_each_mapping_once():
    muscles = {73: {1: 1.0, 2: 0.5}}
    actual = [
        dict(exercise_id=73, reps=5, weight_kg=100),
        dict(exercise_id=73, reps=5, weight_kg=None),
    ]
    assert muscle_volume(actual, muscles) == [
        dict(muscle_id=1, actual_volume_kg=None),
        dict(muscle_id=2, actual_volume_kg=None),
    ]
    planned = [dict(exercise_id=73, sets=2, reps=5, target_weight_kg=100)]
    assert muscle_volume(planned, muscles, planned=True) == [
        dict(muscle_id=1, target_volume_kg=1000),
        dict(muscle_id=2, target_volume_kg=500),
    ]


def test_optional_context_uses_scoped_port_and_prior_day_cutoff():
    calls = []

    class Dal:
        def get_latest_training_maxes_for_profile(self, profile_id):
            assert profile_id == 5
            return {"bench": 100}

        def get_strength_facts_for_profile(self, profile_id, **window):
            calls.append((profile_id, window))
            return dict(**window,profile_id=profile_id,timezone="UTC",status="available",load_status="available",connection_id="archive",workouts=[{"volume_kg":500}])

        def get_latest_training_maxes(self):
            raise AssertionError("global fallback")

    dal = Dal()
    reader = ProfileStrengthReader(dal, SimpleNamespace(id=5,is_active=True,timezone="UTC"))
    context = ContextAssembler(dal, strength_source=reader).assemble(
        plan_start_date=date(2026, 9, 8), week_number=1
    )
    assert context.recent_strength_workload == 500
    assert context.training_maxes == {"bench": 100}
    assert context.adherence_ratio is None
    assert calls == [(5, dict(start_date=date(2026, 8, 25), end_date=date(2026, 9, 7)))]


def test_optional_context_keeps_unknown_strength_unavailable():
    class Dal:
        def get_latest_training_maxes_for_profile(self, profile_id):
            return {}

        def get_strength_facts_for_profile(self, profile_id, **window):
            return {"load_status": "partial", "workouts": [{"volume_kg": None}]}

    dal = Dal()
    context = ContextAssembler(
        dal, strength_source=ProfileStrengthReader(dal, SimpleNamespace(id=5,is_active=True,timezone="UTC"))
    ).assemble(plan_start_date=date(2026, 9, 8), week_number=1)
    assert context.recent_strength_workload is None
    assert "limited_strength_history" in context.insufficient_data_flags
