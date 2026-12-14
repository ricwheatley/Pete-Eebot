from datetime import date
from types import SimpleNamespace

import pytest

from pete_e.application.exceptions import ConflictError
from pete_e.application.services import PlanService
from pete_e.application.validation_service import ValidationService
from pete_e.domain.validation import PlanContext


@pytest.mark.parametrize("owner", [None, {}, {"profile_id": 5}])
def test_owned_or_unresolved_repair_cannot_read_global_maxima(owner):
    dal = SimpleNamespace(
        get_plan_owner=lambda plan_id: owner,
        get_latest_training_maxes=lambda: pytest.fail("global training max read"),
    )
    with pytest.raises(ConflictError, match="Owned target repair"):
        PlanService(dal).repair_missing_percentage_targets(plan_id=7, weeks=1)




def test_repair_rechecks_owner_after_successful_preflight():
    owners = iter([{"profile_id": None}, {"profile_id": 5}])
    dal = SimpleNamespace(
        get_plan_owner=lambda plan_id: next(owners),
        get_latest_training_maxes=lambda: pytest.fail("global training max read"),
    )
    service = PlanService(dal)
    service.strength_test_service = SimpleNamespace(
        evaluate_latest_test_week_and_update_tms=lambda: pytest.fail(
            "legacy assessment"
        )
    )
    service.check_target_repair_available(plan_id=7)
    with pytest.raises(ConflictError, match="Owned target repair"):
        service.repair_missing_percentage_targets(plan_id=7, weeks=1)


@pytest.mark.parametrize(
    "status", ["empty", "unsupported", "partial", "stale", "unavailable"]
)
def test_readiness_does_not_interpret_unavailable_volume_as_nonadherence(status):
    service = ValidationService(SimpleNamespace())
    payload = dict(
        historical_rows=[],
        planned_rows=[dict(muscle_id=1, target_volume_kg=500)],
        actual_rows=[],
        strength_evidence=dict(status=status),
    )
    decision = service._assess_payload(
        date(2026, 9, 14),
        payload=payload,
        plan_context=PlanContext(plan_id=7, start_date=date(2026, 9, 7)),
    )
    assert decision.source_summary["adherence"] is None
    assert decision.source_summary["strength_evidence"]["status"] == status


def test_explicit_profile_adherence_does_not_fall_back_when_source_is_missing():
    calls = []

    class Dal:
        def get_data_for_validation_for_profile(self, profile_id, week_start):
            calls.append(profile_id)
            return {"strength_evidence": {"status": "unavailable"}}

        def get_data_for_validation(self, week_start):
            pytest.fail("global validation fallback")

    assert (
        ValidationService(Dal()).get_adherence_snapshot(date(2026, 9, 14), profile_id=9)
        is None
    )
    assert calls == [9]
