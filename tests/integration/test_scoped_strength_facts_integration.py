"""Step 15: real disposable PostgreSQL; no live provider requests."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from pete_e.application.strength_test import StrengthTestService
from pete_e.domain.provider_connection import ConnectionUnavailable
from pete_e.domain.strength_facts import repetition_facts
from pete_e.domain.wger_workouts import WgerWorkoutOmission, WgerOutcomeOmissionReason
from pete_e.infrastructure.postgres_dal import PostgresDal
from pete_e.infrastructure.scoped_strength_repository import ScopedStrengthRepository
from tests.integration.test_wger_evidence_integration import (
    source,
    reconcile,
    read,
    row,
    query,
    assessment,
    START,
    END,
)

from tests.integration import test_wger_evidence_integration as evidence_support

runtime = evidence_support.runtime
pytestmark = pytest.mark.integration


def test_null_and_unverified_maxima_never_enter_any_profile(runtime):
    dal = PostgresDal(runtime.pool)
    query(
        runtime,
        """INSERT INTO training_max(profile_id,lift_code,tm_kg,source,measured_at)
        VALUES (NULL,'bench',900,'legacy',%s),(%s,'bench',800,'unverified',%s) RETURNING id""",
        (START, runtime.a, START),
    )
    for owner in (runtime.a, runtime.b):
        assert dal.get_latest_training_maxes_for_profile(owner) == {}
        assert dal.get_latest_training_max_sources_for_profile(owner) == {}
        assert dal.get_latest_training_max_date_for_profile(owner) is None
    query(runtime, "UPDATE user_profiles SET is_default=false RETURNING id")
    query(
        runtime,
        "UPDATE user_profiles SET is_default=true WHERE id=%s RETURNING id",
        (runtime.b,),
    )
    assert dal.get_latest_training_maxes_for_profile(runtime.b) == {}
    assert dal.get_latest_training_maxes() == {"bench": Decimal(900)}
    assert query(runtime, "SELECT count(*) FROM training_max") == [(2,)]


def test_tm_current_revision_retry_recompute_and_lifecycle(runtime):
    a = source(runtime, runtime.a)
    b = source(runtime, runtime.b, legacy=False, url="https://other.example/api/v2")
    context = assessment(runtime, runtime.a)
    dal = PostgresDal(runtime.pool)
    service = StrengthTestService(dal)
    identity = uuid4()
    reconcile(runtime, a, [row()], import_id=identity)
    service.evaluate_managed_test_week_and_update_tms(context)
    assert dal.get_latest_training_maxes_for_profile(runtime.a) == {
        "bench": Decimal(105)
    }
    from pete_e.application.composition import provide_plan_generation_context_assembler

    assembler = provide_plan_generation_context_assembler(dal=dal)

    def snapshot():
        return assembler.assemble_for_profile(
            generation_date=END + timedelta(days=1), profile_id=runtime.a
        )

    initial = snapshot()
    assert initial.training_maxes == {"bench": Decimal(105)}
    assert set(initial.provenance.training_max_assessments) == {"bench"}
    assert not initial.can_generate_loaded_plan
    reconcile(runtime, a, [row()], import_id=identity)
    assert snapshot().snapshot_id == initial.snapshot_id
    reconcile(runtime, b, [row(weight=900)])
    assert dal.get_latest_training_maxes_for_profile(runtime.a)["bench"] == 105
    reconcile(runtime, a, [row(weight=110)])
    assert dal.get_latest_training_maxes_for_profile(runtime.a) == {}
    assert not snapshot().training_maxes
    service.evaluate_managed_test_week_and_update_tms(context)
    assert dal.get_latest_training_maxes_for_profile(runtime.a)["bench"] == 115
    assert query(runtime, "SELECT count(*) FROM wger_strength_assessments") == [(2,)]
    runtime.repository.disconnect(a)
    assert dal.get_latest_training_maxes_for_profile(runtime.a) == {}
    query(
        runtime,
        "UPDATE provider_connections SET connected=true WHERE id=%s RETURNING id",
        (a.id,),
    )
    assert dal.get_latest_training_maxes_for_profile(runtime.a)["bench"] == 115
    query(
        runtime,
        "UPDATE user_profiles SET is_active=false WHERE id=%s RETURNING id",
        (runtime.a,),
    )
    assert dal.get_latest_training_maxes_for_profile(runtime.a) == {}
    assert query(runtime, "SELECT count(*) FROM wger_strength_assessments") == [(2,)]


def test_identical_new_fetch_requires_reassessment_and_empty_keeps_history(runtime):
    a = source(runtime, runtime.a)
    context = assessment(runtime, runtime.a)
    dal = PostgresDal(runtime.pool)
    reconcile(runtime, a, [row()])
    StrengthTestService(dal).evaluate_managed_test_week_and_update_tms(context)
    reconcile(runtime, a, [row()])
    assert dal.get_latest_training_maxes_for_profile(runtime.a) == {}
    StrengthTestService(dal).evaluate_managed_test_week_and_update_tms(context)
    assert dal.get_latest_training_maxes_for_profile(runtime.a)
    reconcile(runtime, a)
    assert dal.get_latest_training_maxes_for_profile(runtime.a) == {}
    result = StrengthTestService(dal).evaluate_managed_test_week_and_update_tms(context)
    assert result.lifts_updated == 0
    assert query(runtime, "SELECT count(*) FROM training_max") == [(1,)]
    assert query(runtime, "SELECT count(*) FROM wger_strength_assessments")[0][0] >= 2


@pytest.mark.parametrize(
    "weight,load_status,volume",
    [(100, "available", 500), (None, "partial", None), (0, "available", 0)],
)
def test_owned_workload_preserves_load_and_secondary_gate(
    runtime, weight, load_status, volume
):
    a = source(runtime, runtime.a)
    b = source(runtime, runtime.b, legacy=False, url="https://other.example/api/v2")
    reconcile(runtime, a, [row(weight=weight)])
    reconcile(runtime, b, [row(weight=900)])
    dal = PostgresDal(runtime.pool)
    facts = dal.get_strength_facts_for_profile(
        runtime.a, start_date=START, end_date=END
    )
    assert facts["workload_kg"] == volume
    assert facts["load_status"] == load_status
    assert facts["connection_id"] == str(a.id)
    assert repetition_facts(read(runtime, b))["workload_kg"] == 4500
    with pytest.raises(ConnectionUnavailable):
        dal.get_strength_facts_for_profile(runtime.b, start_date=START, end_date=END)
    query(runtime, "UPDATE user_profiles SET is_default=false RETURNING id")
    query(
        runtime,
        "UPDATE user_profiles SET is_default=true WHERE id=%s RETURNING id",
        (runtime.b,),
    )
    assert (
        dal.get_strength_facts_for_profile(runtime.a, start_date=START, end_date=END)[
            "workload_kg"
        ]
        == volume
    )
    runtime.repository.disconnect(a)
    with pytest.raises(ConnectionUnavailable):
        dal.get_strength_facts_for_profile(runtime.b, start_date=START, end_date=END)


def test_empty_partial_unsupported_failed_and_stale_are_not_zero(runtime):
    a = source(runtime, runtime.a)
    dal = PostgresDal(runtime.pool)

    def facts():
        return dal.get_strength_facts_for_profile(
            runtime.a, start_date=START, end_date=END
        )

    reconcile(runtime, a)
    assert facts()["status"] == "empty" and facts()["workload_kg"] is None
    omission = WgerWorkoutOmission(
        "2", 73, row().performed_at, START, WgerOutcomeOmissionReason.TIME_UNSUPPORTED
    )
    reconcile(runtime, a, omissions=[omission])
    assert facts()["status"] == "unsupported" and facts()["workload_kg"] is None
    reconcile(runtime, a, [row()], omissions=[omission])
    assert facts()["status"] == "partial" and facts()["workload_kg"] is None
    reconcile(runtime, a, [row()])
    stale = repetition_facts(
        read(runtime, a), now=datetime.now(timezone.utc) + timedelta(days=8)
    )
    assert stale["status"] == "stale" and stale["workload_kg"] is None
    dal.record_wger_import_failure(binding=a, start_date=START, end_date=END)
    assert facts()["status"] == "unavailable" and facts()["workouts"] == []
    assert query(runtime, "SELECT count(*) FROM wger_evidence_current") == [(1,)]


def comparison_plan(runtime, owner, weight=100):
    context = assessment(runtime, owner)
    query(
        runtime,
        "UPDATE training_plan_workouts SET sets=1,reps=5,target_weight_kg=%s RETURNING id",
        (weight,),
    )
    query(
        runtime,
        "INSERT INTO wger_muscle(id,name,is_front) VALUES (9901,'primary',true),(9902,'secondary',false) ON CONFLICT DO NOTHING RETURNING id",
    )
    query(
        runtime,
        "INSERT INTO wger_exercise_muscle_primary VALUES (73,9901) ON CONFLICT DO NOTHING RETURNING exercise_id",
    )
    query(
        runtime,
        "INSERT INTO wger_exercise_muscle_secondary VALUES (73,9902) ON CONFLICT DO NOTHING RETURNING exercise_id",
    )
    return context.assessment_plan_id


def test_scoped_comparison_uses_same_projection_and_never_date_linkage(runtime):
    a = source(runtime, runtime.a)
    plan = comparison_plan(runtime, runtime.a)
    reconcile(runtime, a, [row()])
    repository = ScopedStrengthRepository(runtime.pool)
    result = repository.comparison(runtime.a, plan, START, END)
    assert result["status"] == "available"
    assert result["prescription_completion"] == "unavailable"
    assert result["planned_rows"] == [
        dict(muscle_id=9901, target_volume_kg=500),
        dict(muscle_id=9902, target_volume_kg=250),
    ]
    assert result["actual_rows"] == [
        dict(muscle_id=9901, actual_volume_kg=500),
        dict(muscle_id=9902, actual_volume_kg=250),
    ]
    assert repository.comparison(runtime.b, plan, START, END)["status"] == "unavailable"
    payload = PostgresDal(runtime.pool).get_data_for_validation_for_plan(
        plan, END + timedelta(days=1)
    )
    assert payload["actual_rows"] == result["actual_rows"]
    reconcile(runtime, a)
    payload = PostgresDal(runtime.pool).get_data_for_validation_for_plan(
        plan, END + timedelta(days=1)
    )
    assert payload["planned_rows"] == payload["actual_rows"] == []
    assert payload["strength_evidence"]["status"] == "empty"


def test_comparison_unknown_target_timezone_change_and_legacy_state(runtime):
    a = source(runtime, runtime.a)
    plan = comparison_plan(runtime, runtime.a, weight=None)
    reconcile(runtime, a, [row()])
    repository = ScopedStrengthRepository(runtime.pool)
    assert repository.comparison(runtime.a, plan, START, END)["status"] == "partial"
    query(
        runtime,
        "UPDATE user_profiles SET timezone='UTC' WHERE id=%s RETURNING id",
        (runtime.a,),
    )
    assert (
        repository.comparison(runtime.a, plan, START, END)["reason"]
        == "incompatible_day_convention"
    )
    query(
        runtime,
        "UPDATE exercise_difficulty_unlock_state SET current_cap=10 RETURNING current_cap",
    )
    dal = PostgresDal(runtime.pool)
    for owner in (runtime.a, runtime.b, None):
        cap = dal.get_exercise_difficulty_cap(profile_id=owner)
        assert cap["current_cap"] == 2 and not cap["evidence"]["available"]
        assert cap["profile_id"] == owner
    assert query(
        runtime, "SELECT current_cap FROM exercise_difficulty_unlock_state"
    ) == [(10,)]
