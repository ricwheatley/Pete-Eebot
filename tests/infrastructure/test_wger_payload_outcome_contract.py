"""Offline characterization of current Wger boundaries, not provider emulation."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict
from datetime import date
from decimal import Decimal
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import yaml

from pete_e.application.services import WgerExportService
from pete_e.domain.prescription_validation import (
    PrescriptionValidationError,
    validate_wger_payload_prescriptions,
)
from pete_e.infrastructure.postgres_dal import PostgresDal
from pete_e.infrastructure.wger_client import WgerClient
from pete_e.infrastructure.wger_workout_ingestor import WgerWorkoutLogIngestor

pytestmark = pytest.mark.contract
ROOT = Path(__file__).resolve().parents[2]
START, END = date(2026, 8, 17), date(2026, 8, 23)


def fixture(name):
    return json.loads((ROOT / "tests/fixtures/wger" / name).read_text())


class RecordingClient(WgerClient):
    """Replace only the application's HTTP port; run actual client serialization."""

    def __init__(self, outcomes=None):
        super().__init__()
        self.outcomes = outcomes or fixture("v2_2_5_outcomes.json")
        self.calls = []
        self.next_id = 100

    def _request(self, method, path, **kwargs):
        self.calls.append((method, path, deepcopy(kwargs)))
        if method == "GET":
            endpoint = path.split("?")[0].rstrip("/").rsplit("/", 1)[-1]
            key = {
                "workoutlog": "logs",
                "setting-weightunit": "weight_units",
                "setting-repetitionunit": "repetition_units",
            }.get(endpoint)
            if key:
                return {"results": self.outcomes[key], "next": None}
            raise AssertionError(f"Unexpected GET {path}")
        assert method == "POST"
        if path.endswith("-config/"):
            return {}  # Client ignores config response bodies.
        self.next_id += 1
        return {"id": self.next_id, **kwargs["json"]}


class RecordingRepository:
    def __init__(self):
        self.windows = []
        self.validated = []

    def reconcile_wger_logs(self, **kwargs):
        self.windows.append(kwargs)
        return len(kwargs["workout_sets"])

    def validate_wger_exercise_ids(self, ids):
        self.validated.append(ids)


def ingest(outcomes, *, dry_run=False):
    repository, client = RecordingRepository(), RecordingClient(outcomes)
    result = WgerWorkoutLogIngestor(
        repository=repository, client=client, timezone_name="Europe/London"
    ).ingest(start_date=START, end_date=END, dry_run=dry_run)
    return result, repository, client


@pytest.fixture(scope="module")
def schema():
    return yaml.safe_load((ROOT / "docs/wger_openapi.yaml").read_text())


def test_pinned_schema_identity_and_outcome_capabilities(schema):
    assert schema["info"]["version"] == "2.5.0"
    models = schema["components"]["schemas"]
    for name in (
        "Exercise",
        "ExerciseTranslation",
        "Routine",
        "WorkoutLog",
        "WorkoutSession",
    ):
        assert models[name]["properties"]["id"]["type"] == "integer"
    assert models["Exercise"]["properties"]["uuid"]["format"] == "uuid"
    assert models["ExerciseTranslation"]["properties"]["exercise"]["type"] == "integer"
    log_fields = models["WorkoutLog"]["properties"]
    data = fixture("v2_2_5_outcomes.json")
    for log in data["logs"]:
        assert set(log) <= log_fields.keys()
        assert set(models["WorkoutLog"]["required"]) <= log.keys()
    assert set(data["session"]) <= models["WorkoutSession"]["properties"].keys()
    assert {
        "rest",
        "rest_target",
        "slot_entry",
        "next_log",
        "repetitions_target",
    } <= log_fields.keys()
    assert (
        "uuid" not in log_fields
    )  # Local legacy UUID fakes are not this API's ID schema.
    assert models["RoutineRequest"]["properties"]["name"]["maxLength"] == 25
    assert models["RestConfigRequest"]["properties"]["value"]["maximum"] == 1800
    assert {"repetition_unit", "weight_unit", "weight_rounding"} <= models[
        "SlotEntryRequest"
    ]["properties"].keys()


def test_pinned_outcome_relations_do_not_declare_prescription_completion(schema):
    models = schema["components"]["schemas"]
    log = models["WorkoutLog"]["properties"]
    session = models["WorkoutSession"]["properties"]
    for field in ("routine", "slot_entry", "iteration"):
        assert log[field]["nullable"] is True
        assert field not in models["WorkoutLog"]["required"]
    assert log["session"]["readOnly"] is True
    assert models["WorkoutSession"]["required"] == ["id"]
    assert session["day"]["nullable"] is True
    assert session["time_end"]["nullable"] is True
    for fields in (log, session):
        assert not {"completed", "is_completed", "prescription_id"} & fields.keys()
    # Targets are caller-supplied nullable values, not a completion assertion.
    request = models["WorkoutLogRequest"]["properties"]
    assert request["repetitions_target"]["nullable"] is True
    assert request["weight_target"]["nullable"] is True


def test_import_retains_actual_reps_weight_rir_but_loses_target_and_session_context():
    result, repository, client = ingest(fixture("v2_2_5_outcomes.json"))
    assert result.success and result.statuses == {"Wger": "ok"}
    assert (
        result.summary.fetched,
        result.summary.accepted,
        result.summary.skipped,
        result.summary.stored,
    ) == (10, 4, 6, 4)
    rows = repository.windows[0]["workout_sets"]
    assert [r.source_id for r in rows] == ["10", "11", "12", "13"]
    assert [r.set_number for r in rows] == [1, 2, 1, 2]
    assert [r.session_id for r in rows] == ["21", "22", "23", "23"]
    assert [r.weight_kg for r in rows] == [
        Decimal("45.359"),
        Decimal("60.000"),
        Decimal("0"),
        None,
    ]
    assert rows[0].reps == 5 and rows[0].rir == 2.0
    assert rows[0].duration_seconds is None and rows[0].performance is None
    assert set(asdict(rows[0])) == {
        "performance",
        "duration_seconds",
        "source_id",
        "session_id",
        "performed_at",
        "day",
        "exercise_id",
        "set_number",
        "reps",
        "weight_kg",
        "rir",
    }
    assert (
        len(client.calls) == 3
    )  # No workoutsession read; no notes/impression fetched.


def test_unit_ids_are_resolved_from_catalogue_not_hardcoded():
    data = fixture("v2_2_5_outcomes.json")
    for unit in data["weight_units"] + data["repetition_units"]:
        unit["id"] += 100
    for log in data["logs"]:
        for key in ("weight_unit", "repetitions_unit"):
            if log.get(key) is not None:
                log[key] += 100
    result, repository, _ = ingest(data)
    assert result.summary.accepted == 4
    assert repository.windows[0]["workout_sets"][0].weight_kg == Decimal("45.359")


@pytest.mark.parametrize("logs", [[], [4, 5, 6], [7, 8]])
def test_empty_unsupported_and_no_rep_windows_all_reconcile_successfully(logs):
    data = fixture("v2_2_5_outcomes.json")
    data["logs"] = [data["logs"][i] for i in logs]
    result, repository, _ = ingest(data)
    assert result.success and result.alerts == ()
    assert result.summary.accepted == result.summary.stored == 0
    assert result.summary.skipped == len(logs)
    assert len(repository.windows) == 1
    assert {
        k: repository.windows[0][k] for k in ("start_date", "end_date", "workout_sets")
    } == {"start_date": START, "end_date": END, "workout_sets": []}
    assert repository.windows[0]["omissions"] == list(result.summary.omissions)
    assert not hasattr(result.summary, "unsupported")  # Missing is not measured zero.


@pytest.mark.parametrize(
    "changes,reason",
    [
        ({"repetitions_unit": 987}, "unknown repetition unit"),
        ({"repetitions": "5.5"}, "fractional repetitions"),
        ({"weight_unit": 987}, "unknown weight unit"),
        ({"weight": "-1"}, "negative weight"),
        ({"rir": "11"}, "RIR outside"),
    ],
)
def test_invalid_log_aborts_whole_window_before_reconciliation(changes, reason):
    data = fixture("v2_2_5_outcomes.json")
    data["logs"][1].update(changes)
    result, repository, _ = ingest(data)
    assert not result.success and reason in result.error
    assert result.summary is None and repository.windows == []


def test_duplicate_remote_id_is_rejected_even_across_exercises_and_sessions():
    data = fixture("v2_2_5_outcomes.json")
    data["logs"][2]["id"] = data["logs"][0]["id"]
    result, repository, _ = ingest(data)
    assert not result.success and "duplicate workout log id 10" in result.error
    assert repository.windows == []


def test_duplicate_skipped_ids_are_not_checked_and_source_id_ties_sort_as_text():
    data = fixture("v2_2_5_outcomes.json")
    first = data["logs"][0]
    data["logs"] = [
        dict(first, id=2),
        dict(first, id=10),
        dict(first, repetitions_unit=3),
    ]
    result, repository, _ = ingest(data)
    assert result.success and result.summary.skipped == 1
    assert [r.source_id for r in repository.windows[0]["workout_sets"]] == ["10", "2"]


def test_dry_run_validates_only_accepted_exercise_ids():
    result, repository, _ = ingest(fixture("v2_2_5_outcomes.json"), dry_run=True)
    assert result.summary.stored == 0 and repository.windows == []
    assert repository.validated == [[73, 615]]  # Timed exercise 999 never validated.


def test_translation_id_is_not_exercise_id_but_name_lookup_selects_first_match(
    monkeypatch,
):
    data = fixture("v2_2_5_identity.json")
    calls = []

    def request(method, path, **kwargs):
        calls.append((method, path, kwargs))
        assert method == "GET" and path == "/exercise-translation/"
        return {"results": data["translations"], "next": None}

    client = WgerClient()
    monkeypatch.setattr(client, "_request", request)
    exercise_id = client.ensure_custom_exercise(
        name="Synthetic row", description=data["translations"][0]["description"]
    )
    assert exercise_id == data["exercises"][0]["id"] == 615
    assert exercise_id != data["translations"][0]["id"]
    assert len(calls) == 1  # Ambiguous display name is not disambiguated by UUID.


def test_routine_lookup_uses_first_name_date_match_even_if_public(monkeypatch):
    data = fixture("v2_2_5_identity.json")
    client = WgerClient()
    request = MagicMock(return_value=data["routine_page"])
    monkeypatch.setattr(client, "_request", request)
    routine = client.find_or_create_routine(
        "Pete-E Week 2026-08-17", "desc", START, END
    )
    assert routine["id"] == 31 and routine["is_public"] is True
    request.assert_called_once_with(
        "GET",
        "/routine/",
        params={"name": "Pete-E Week 2026-08-17", "start": "2026-08-17"},
    )  # No owner check, ambiguity rejection, or pagination follow-up.


def test_unbound_normalization_preserves_rows_without_claiming_source_authority():
    data = fixture("v2_2_5_outcomes.json")
    first, repository_a, _ = ingest(data)
    second, repository_b, _ = ingest(deepcopy(data))
    assert first.success and second.success
    assert (
        repository_a.windows[0]["workout_sets"]
        == repository_b.windows[0]["workout_sets"]
    )
    assert first.summary.connection_id is second.summary.connection_id is None
    # These normalization-only ports cannot prove persistence ownership.


def test_export_wire_shape_records_duration_side_load_and_unit_mismatches(schema):
    data = fixture("v2_2_5_export.json")
    payload = data["payload"]
    validate_wger_payload_prescriptions(payload)
    client = RecordingClient()
    service = WgerExportService(
        SimpleNamespace(), client, validation_service=SimpleNamespace()
    )
    trace = service._write_payload_days(
        payload=payload, start_date=START, routine_id=31
    )
    entries = [kw["json"] for _, path, kw in client.calls if path == "/slot-entry/"]
    assert entries == data["expected_entries"]
    configs = [
        (path, kw["json"]) for _, path, kw in client.calls if path.endswith("-config/")
    ]
    assert configs == [
        (
            path,
            {
                "slot_entry": entry,
                "iteration": 1,
                "value": value,
                "operation": "r",
                "step": "na",
                "repeat": False,
            },
        )
        for path, entry, value in data["expected_configs"]
    ]
    assert client.calls[0] == (
        "POST",
        "/day/",
        {"json": {"routine": 31, "order": 1, "name": "Monday 17 Aug"}},
    )
    assert (
        len(trace[0]["slots"]) == 3
    )  # No separate left/right entries or per-set requests.
    for entry in entries:
        assert (
            set(entry)
            <= schema["components"]["schemas"]["SlotEntryRequest"]["properties"].keys()
        )
        assert (
            not {
                "weight_unit",
                "repetition_unit",
                "weight_rounding",
                "repetition_rounding",
            }
            & entry.keys()
        )
    service._verify_written_payload(payload=payload, api_trace=trace)
    assert all(
        method == "POST" for method, _, _ in client.calls
    )  # No computed readback.


def test_duration_without_fake_repetitions_fails_current_validation():
    payload = fixture("v2_2_5_export.json")["payload"]
    payload["days"][0]["exercises"][1]["reps"] = None
    with pytest.raises(PrescriptionValidationError, match="invalid reps"):
        validate_wger_payload_prescriptions(payload)


def test_legacy_rows_without_a_policy_inherit_main_rest_and_explicit_rest_is_overwritten():
    from pete_e.domain import schedule_rules

    payload = {
        "days": [
            {
                "exercises": [
                    {
                        "exercise": schedule_rules.BENCH_ID,
                        "sets": 1,
                        "reps": 5,
                        "rest_seconds": 15,
                    }
                    for _ in range(4)
                ]
            }
        ]
    }
    service = WgerExportService(
        SimpleNamespace(), RecordingClient(), validation_service=SimpleNamespace()
    )
    service._annotate_week_payload(payload, week_number=2)
    entries = payload["days"][0]["exercises"]
    assert [e.get("entry_type") for e in entries] == [
        "warmup",
        "warmup",
        "warmup",
        None,
    ]
    assert [e["rest_seconds"] for e in entries] == [165] * 4


def test_unbound_empty_reconciliation_is_rejected_before_sql(monkeypatch):
    from pete_e.domain.provider_connection import ConnectionUnavailable

    pool = MagicMock()
    monkeypatch.setattr("pete_e.infrastructure.postgres_dal.get_pool", lambda: pool)
    with pytest.raises(ConnectionUnavailable):
        PostgresDal().reconcile_wger_logs(
            binding=None,
            import_id=None,
            start_date=START,
            end_date=END,
            workout_sets=[],
            omissions=[],
            raw_logs=[],
            exercise_uuids={},
        )
    pool.connection.assert_not_called()


def test_unscoped_export_ledger_ports_are_retired():
    # W01 characterized the old checksum bug. 13b retains those rows as history,
    # with authoritative state and equal-payload replacement tested on real PG.
    assert not hasattr(PostgresDal, "record_wger_export")
    assert not hasattr(PostgresDal, "was_week_exported")
