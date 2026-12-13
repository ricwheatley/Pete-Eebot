"""Join retained commands, adjusted prescriptions and imported synthetic v2 logs."""

from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

from pete_e.api_routes import web  # noqa: F401  # Initialize console route dependencies.
from pete_e.application.plan_read_model import PlanReadModel
from pete_e.application.web_console import _aggregate_plan_preview_rows
from pete_e.domain.provider_connection import ConnectionUnavailable
from pete_e.application.services import WgerExportService
from pete_e.application.wger_export_state import (
    ExportOutcomeUnknown,
    ExportVerificationFailed,
)
from pete_e.domain.equipment import EquipmentError
from pete_e.domain.exercise_performance import ExercisePerformance
from pete_e.domain.strength_facts import repetition_facts
from pete_e.infrastructure.postgres_dal import PostgresDal
from pete_e.infrastructure.wger_evidence_repository import (
    PostgresWgerEvidenceRepository,
)
from pete_e.infrastructure.wger_export_repository import PostgresWgerExportRepository
from pete_e.infrastructure.wger_workout_ingestor import WgerWorkoutLogIngestor
from tests.integration import test_equipment_integration as equipment
from tests.integration import test_profile_commands_integration as commands
from tests.integration import test_w05_rest as rest
from tests.wger_export_support import CATALOG_UUID, WgerServer

pytestmark = pytest.mark.integration
runtime = equipment.runtime
START = equipment.START
HOLD = "00000000-0000-4000-8000-000000000801"


class Transport(WgerServer):
    def __init__(self):
        super().__init__()
        self.objects["exercise", 801] = dict(id=801, uuid=HOLD)
        self.logs = []
        self.fetches = 0

    def send(self, method, url, **kwargs):
        path = urlsplit(url).path
        assert path.startswith("/api/v2/")
        if method == "GET":
            if path == "/api/v2/setting-repetitionunit/":
                return dict(
                    results=[
                        dict(id=41, name="Repetitions", unit_type="REPETITIONS"),
                        dict(id=43, name="s", unit_type="TIME", multiplier=1),
                    ],
                    next=None,
                )
            if path == "/api/v2/setting-weightunit/":
                return dict(results=[dict(id=51, name="kg")], next=None)
            if path == "/api/v2/workoutlog/":
                self.fetches += 1
                return dict(results=self.logs, next=None)
        return super().send(method, url, **kwargs)

    def entries(self, routine):
        for (kind, key), entry in self.objects.items():
            if kind != "slot-entry":
                continue
            slot = self.objects["slot", entry["slot"]]
            if self.objects["day", slot["day"]]["routine"] == routine:
                yield (
                    entry,
                    {
                        name: float(body["value"])
                        for (name, _), body in self.objects.items()
                        if body.get("slot_entry") == key
                    },
                )


@pytest.fixture
def week(runtime):
    source = equipment.exports.configured(runtime, runtime.a)
    dal = PostgresDal(runtime.pool)
    with runtime.pool.connection() as conn:
        conn.execute(
            "INSERT INTO wger_exercise(id,uuid,name) VALUES(801,%s,'Synthetic catalog')",
            (HOLD,),
        )
    dal.save_exercise_performance_metadata(
        ExercisePerformance(
            CATALOG_UUID,
            "weighted_repetitions",
            "repetitions",
            "kg",
            "unilateral",
            "per_side",
            "review",
        )
    )
    dal.save_exercise_performance_metadata(
        ExercisePerformance(
            HOLD,
            "weighted_hold",
            "seconds",
            "kg",
            "bilateral",
            "not_applicable",
            "review",
        )
    )
    plans = {}
    for owner, revision, kg, seconds in [
        (runtime.a, 1, 10, 37),
        (runtime.b, 0, 12, 81),
    ]:
        device = dict(kind="dumbbell", weights=[8, kg, kg + 2])
        equipment.put(runtime, owner, revision, {CATALOG_UUID: device, HOLD: device})
        rest.put(
            runtime,
            owner,
            0,
            {"assistance": seconds},
            {CATALOG_UUID: {"assistance": seconds + 1}},
        )
        workouts = [
            dict(
                day_of_week=1,
                sets=3,
                exercise_id=ex,
                reps=reps,
                target_weight_kg=11,
                comment="Right 99 kg",
                details=dict(rest_group="assistance", **details),
            )
            for ex, reps, details in [
                (615, 8, {}),
                (801, None, dict(duration_seconds=30)),
            ]
        ]
        plans[owner] = dal.save_full_plan_for_profile(
            owner,
            dict(
                start_date=START,
                weeks=1,
                plan_weeks=[dict(week_number=1, workouts=workouts)],
            ),
        )
    server = Transport()
    client = runtime.service.client("wger", profile_id=runtime.a)
    client._request_once = server.send
    export = WgerExportService(dal, client, validation_service=SimpleNamespace())
    return SimpleNamespace(
        source=source,
        dal=dal,
        server=server,
        export=export,
        ingestor=WgerWorkoutLogIngestor(repository=dal, client=client),
        ledger=PostgresWgerExportRepository(runtime.pool),
        commands=commands.CommandTargetRepository(runtime.pool),
        args=dict(plan_id=plans[runtime.a], week_number=1, start_date=START),
        other=plans[runtime.b],
    )


def test_adjusted_replacement_rechecks_authority_and_recovers_lost_cleanup(
    runtime, week
):
    server = week.server
    pid = week.args["plan_id"]
    other = week.dal.get_plan_week_rows(week.other, 1)
    assert [
        (r["target_weight_kg"], r["details"]["rest_policy"]["seconds"]) for r in other
    ] == [(12, 82), (12, 81)]
    original = week.export.replace_stored_plan_week(**week.args, request_key="baseline")
    old = original["routine_id"]
    week.dal.apply_plan_adjustment(
        plan_id=pid,
        week_number=1,
        week_start_date=START,
        policy_version="w06",
        source_data_hash="a" * 64,
        baseline_prescription_hash="b" * 64,
        set_multiplier=0.7,
        rir_increment=1,
        source_summary={},
        decision_payload={},
    )
    actor = commands.user(runtime, runtime.a)
    saved = commands.target(
        runtime,
        profile=runtime.a,
        principal=actor,
        operation="wger_week_replace",
        parameters={"week_start": START.isoformat()},
    )

    def replace():
        with week.commands.execution(saved.id):
            assert week.dal.get_plan_week_rows(week.other, 1) == []
            return week.export.replace_stored_plan_week(**week.args)

    server.alter_read = (
        lambda kind, row: dict(row, value=999) if kind == "rest-config" else row
    )
    with pytest.raises(ExportVerificationFailed, match="rest-config"):
        replace()
    server.alter_read = None
    assert str(week.ledger.current(week.source, START)["id"]) == original["intent_id"]
    pending = week.ledger.pending(week.source, START)
    writes = server.writes()
    with runtime.pool.connection() as conn:
        conn.execute("UPDATE user_profiles SET is_default=false")
        conn.execute(
            "UPDATE user_profiles SET is_default=true WHERE id=%s", (runtime.b,)
        )
        conn.execute(
            "DELETE FROM auth_user_profiles WHERE user_id=%s", (actor.user.id,)
        )
    rest.put(runtime, runtime.a, 1, {"assistance": 110})
    with pytest.raises(commands.NotFoundError):
        replace()
    with runtime.pool.connection() as conn:
        conn.execute(
            "INSERT INTO auth_user_profiles(user_id,profile_id) VALUES (%s,%s)",
            (actor.user.id, runtime.a),
        )
    with pytest.raises(ConnectionUnavailable, match="Plan owner"):
        week.export.replace_stored_plan_week(
            plan_id=week.other, week_number=1, start_date=START
        )
    equipment.put(runtime, runtime.a, 2, {})
    with pytest.raises(EquipmentError):
        replace()
    assert server.writes() == writes
    equipment.put(
        runtime,
        runtime.a,
        3,
        {key: dict(kind="dumbbell", weights=[10]) for key in (CATALOG_UUID, HOLD)},
    )
    server.fail_after = ("DELETE", "routine")
    with pytest.raises(ExportOutcomeUnknown):
        replace()
    current = week.ledger.current(week.source, START)
    assert current["id"] == pending["id"] and current["phase"] == "published"
    assert ("routine", old) not in server.objects
    assert [(m, p) for m, p, _ in server.writes()[len(writes) :]] == [
        ("PATCH", f"routine/{current['routine_id']}"),
        ("DELETE", f"routine/{old}"),
    ]
    after = server.writes()
    checkpoint = len(server.calls)
    recovered = replace()
    assert ("GET", f"routine/{old}", {}) in server.calls[checkpoint:]
    assert recovered["routine_id"] == current["routine_id"]
    assert recovered == replace()
    assert server.writes() == after
    assert recovered["connection_id"] == str(week.source.id)
    assert week.ledger.pending(week.source, START) is None
    assert week.dal.get_plan_week_rows(week.other, 1) == other
    trace = week.dal.get_plan_decision_trace(pid, 1)[-1]["payload"]["rest"]
    assert [(r["source"], r["seconds"]) for r in trace] == [
        ("exercise", 38),
        ("profile", 37),
    ]
    preview = _aggregate_plan_preview_rows(
        PlanReadModel(week.dal).plan_for_week(START, profile_id=runtime.a)["rows"]
    )
    # The console totals physical sets. The journal retains sets per entry.
    assert [
        (r["sets"], r["reps"], r["rest_seconds"], r["target_volume_kg"])
        for r in preview
    ] == [(4, 32, 38, 320), (2, None, 37, None)]
    frozen = current["payload"]["days"][0]["exercises"]
    assert [(e["side"], e["sets"], e["rest_seconds"]) for e in frozen] == [
        ("left", 2, 38),
        ("right", 2, 38),
        (None, 2, 37),
    ]
    for e in frozen:
        assert e["details"]["load_history"][0]["calculated_kg"] == "11"
        assert e["export_load"]["revision"] == 2
    assert [
        (
            entry["exercise"],
            entry["repetition_unit"],
            entry["weight_unit"],
            cfg["sets-config"],
            cfg["repetitions-config"],
            cfg["weight-config"],
            cfg["rest-config"],
        )
        for entry, cfg in server.entries(recovered["routine_id"])
    ] == [
        (615, 41, 51, 2, 8, 10, 38),
        (615, 41, 51, 2, 8, 10, 38),
        (801, 43, 51, 2, 30, 10, 37),
    ]


def test_publication_does_not_reinterpret_retained_observations(runtime, week):
    server = week.server
    server.alter_read = (
        lambda kind, row: dict(row, repetition_unit=41)
        if kind == "slot-entry" and row["exercise"] == 801
        else row
    )
    with pytest.raises(ExportVerificationFailed):
        week.export.replace_stored_plan_week(**week.args, request_key="mixed")
    pending = week.ledger.pending(week.source, START)
    routine = week.ledger.routine(week.source, pending["id"])
    assert week.ledger.current(week.source, START) is None
    # One log per entry, deliberately fewer than the prescribed sets.
    # Supply a real slot but the wrong routine on the second side.
    for i, (entry, cfg) in enumerate(server.entries(routine), 1):
        server.logs.append(
            dict(
                id=i,
                exercise=entry["exercise"],
                date=START.isoformat(),
                session=1,
                routine=routine if i != 2 else routine + 100,
                slot_entry=entry["id"],
                repetitions=cfg["repetitions-config"],
                repetitions_unit=entry["repetition_unit"],
                weight=cfg["weight-config"],
                weight_unit=entry["weight_unit"],
                comment="Right",
            )
        )
    assert len(server.logs) == 3

    def observe(command):
        with week.commands.execution(command.id):
            result = week.ingestor.ingest(start_date=START, end_date=START)
            assert result.success, result.error
        repo = PostgresWgerEvidenceRepository(runtime.pool)
        with repo.for_profile(runtime.a, start_date=START, end_date=START) as evidence:
            facts = repetition_facts(evidence)
        assert facts["profile_id"] == runtime.a
        assert facts["connection_id"] == str(week.source.id)
        assert facts["observed_duration_seconds"] == 30
        assert facts["workouts"][0]["volume_kg"] == 160
        assert facts["workouts"][0]["sets"] == 2
        rows = facts["performance_outcomes"]
        assert next(r["weight_kg"] for r in rows if r["exercise_id"] == 801) == 10
        return (
            result.summary,
            facts["coverage"],
            {r["remote_id"]: r.get("prescribed_side") for r in rows},
        )

    sync = commands.target(runtime, profile=runtime.a, operation="sync")
    before = observe(sync)
    assert before[2] == {1: None, 2: None, 3: None}
    server.alter_read = None
    published = week.export.replace_stored_plan_week(**week.args, request_key="mixed")
    assert published["routine_id"] == routine
    assert observe(sync) == before
    assert server.fetches == 1
    fresh = observe(commands.target(runtime, profile=runtime.a, operation="sync"))
    assert fresh[0].import_id != before[0].import_id
    assert fresh[2] == {1: "left", 2: None, 3: None}
    # Retrying the earlier command returns its own receipt without republishing it.
    assert observe(sync) == (before[0], fresh[1], fresh[2])
    assert server.fetches == 2
