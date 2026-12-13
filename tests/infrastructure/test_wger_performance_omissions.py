from dataclasses import replace

import pytest

from pete_e.domain.wger_workouts import (
    WgerWorkoutImportSummary,
    WgerWorkoutIngestResult,
)
from tests.infrastructure.test_wger_payload_outcome_contract import (
    END,
    START,
    fixture,
    ingest,
)


pytestmark = pytest.mark.contract


def test_mixed_outcomes_expose_incomplete_evidence_without_fabricated_performance():
    result, repository, _ = ingest(fixture("v2_2_5_outcomes.json"))
    omissions = result.summary.omissions
    assert [(item.source_id, item.reason, item.status) for item in omissions] == [
        ("14", "time_unsupported", "unsupported"),
        ("15", "time_unsupported", "unsupported"),
        ("16", "distance_unsupported", "unsupported"),
        ("17", "repetitions_missing", "unavailable"),
        ("18", "repetitions_nonpositive", "unavailable"),
        ("19", "outside_window", "excluded"),
    ]
    assert result.repetition_evidence_status == "partial"
    assert result.summary.skipped == len(omissions)
    assert len(repository.windows[0]["workout_sets"]) == 4
    assert all(
        not hasattr(item, "duration_seconds") and not hasattr(item, "side")
        for item in omissions
    )
    assert (
        omissions[0].exercise_id == 999
    )  # Unknown accepted-catalog membership is not fabricated.


@pytest.mark.parametrize(
    "indices,status",
    [
        ([], "empty"),
        ([4, 5, 6], "unavailable"),
        ([7, 8], "unavailable"),
        ([0, 4], "partial"),
        ([0, 9], "available"),
        ([9], "empty"),
    ],
)
def test_empty_partial_unsupported_and_outside_window_are_distinct(indices, status):
    data = fixture("v2_2_5_outcomes.json")
    data["logs"] = [data["logs"][index] for index in indices]
    result, _, _ = ingest(data)
    assert result.success
    assert result.repetition_evidence_status == status


def test_out_of_window_unsupported_row_keeps_reason_but_does_not_reduce_window_coverage():
    data = fixture("v2_2_5_outcomes.json")
    data["logs"] = [data["logs"][4]]
    data["logs"][0]["date"] = "2026-08-24T12:00:00Z"
    result, _, _ = ingest(data)
    assert result.summary.omissions[0].reason == "time_unsupported"
    assert result.repetition_evidence_status == "empty"


def test_failed_and_legacy_count_only_summaries_cannot_claim_zero_activity():
    assert (
        WgerWorkoutIngestResult(success=False).repetition_evidence_status
        == "unavailable"
    )
    summary = WgerWorkoutImportSummary(START, END, 1, 0, 1, 0)
    assert summary.repetition_evidence_status == "unavailable"
    result, _, _ = ingest(fixture("v2_2_5_outcomes.json"), dry_run=True)
    assert result.repetition_evidence_status == "partial"
    assert result.summary.stored == 0
    assert replace(result, success=False).repetition_evidence_status == "unavailable"


def test_unknown_units_still_fail_before_reconciliation_and_report_unavailable():
    data = fixture("v2_2_5_outcomes.json")
    data["logs"][0]["repetitions_unit"] = 999999
    result, repository, _ = ingest(data)
    assert not result.success and result.summary is None
    assert result.repetition_evidence_status == "unavailable"
    assert repository.windows == []
