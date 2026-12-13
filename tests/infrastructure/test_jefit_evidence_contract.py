"""Synthetic audit shape and refusal cases."""

from copy import deepcopy

import pytest

from pete_e.domain.jefit_evidence import observations
from tests.infrastructure.test_jefit_rest_contract import read

pytestmark = pytest.mark.contract


def test_audit_fields_order_units_and_omissions():
    session = read("sessions.json")[0]
    session["logs"][1]["exercise_id"] = "u_000070123"
    ((facts, reasons),) = observations([session], "701")
    assert reasons == []
    assert (
        facts["date"] == session["date"] and facts["edit_time"] == session["edit_time"]
    )
    assert facts["unit_system"] == "metric"
    assert facts["logs"][1]["exercise_id"] == "u_000070123"
    warm, work, drop, failure = facts["logs"][0]["log_sets"]
    assert warm["interval"] is None and warm["weight"] == 0
    assert work["weight"] == "100.5" and drop["interval"] == 0
    assert "interval" not in failure and failure["reps"] == 0
    assert facts["logs"][-1]["log_sets"][0]["distance"] == "1.5"
    session["notes"] = "sensitive"
    session["logs"][0]["log_sets"][0].pop("weight")
    session["logs"][1]["unit_system"] = "imperial"
    ((facts, reasons),) = observations([session], "701")
    assert "notes" not in facts
    assert set(reasons) == {"unsupported_field", "missing_metric", "unit_conflict"}


def test_ambiguous_parent_conflicting_duplicates_and_omitted_children():
    session = read("sessions.json")[0]
    log = session["logs"][0]
    log["session_id"] += 1
    sets = log["log_sets"]
    sets.extend([deepcopy(sets[0]), dict(sets[0], exercise_log_id=999)])
    ((facts, reasons),) = observations([session], "701")
    assert len(facts["logs"][0]["log_sets"]) == 5
    assert set(reasons) == {"session_parent", "set_parent", "conflicting_log_sets"}
    for logs in (None, []):
        ((facts, reasons),) = observations([dict(session, logs=logs)], "701")
        assert facts["logs"] == logs and "missing_logs" in reasons
    del session["logs"]
    ((facts, reasons),) = observations([session], "701")
    assert "logs" not in facts and "missing_logs" in reasons


@pytest.mark.parametrize(
    "patch",
    [
        {"user_id": True},
        {"user_id": 702},
        {"local_id": 0},
        {"id": None},
        {"logs": {}},
        {"logs": [{"local_id": 1, "user_id": 702}]},
    ],
)
def test_invalid_identity_or_shape(patch):
    with pytest.raises(ValueError):
        observations([dict(read("sessions.json")[0], **patch)], "701")
