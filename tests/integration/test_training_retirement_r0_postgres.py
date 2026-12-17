"""R0. Characterise current dependencies using the guarded JEFIT rehearsal DB."""

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from pete_e.application.api_services import PlanService
from pete_e.application.coach_sessions import dated_runs, plan
from pete_e.application.composition import provide_weekly_plan_message_builder
from pete_e.application.exceptions import ConflictError
from pete_e.application.orchestrator import Orchestrator
from pete_e.application.profile_command_dispatch import execute_saved
from pete_e.cli.profile_jobs import scheduled_targets
from pete_e.domain.coach_calendar import Calendar
from pete_e.infrastructure.command_target_repository import CommandTargetRepository
from pete_e.infrastructure.postgres_dal import PostgresDal
from tests.di_utils import build_stub_container
from tests.integration import test_jefit_daily as rehearsal
from tests.integration.test_profile_commands_integration import (
    historical_target,
    recipient,
    target,
    user,
)
from tests.integration.test_workout_switch import stage

pytestmark = pytest.mark.integration
runtime = rehearsal.runtime
prepared = rehearsal.prepared
daily = rehearsal.daily
MONDAY = date(2026, 10, 5)


def legacy_block(db, owner, label):
    with db.pool.connection() as conn:
        plan_id = conn.execute(
            "INSERT INTO training_plans(profile_id,start_date,weeks,is_active) VALUES (%s,%s,4,true) RETURNING id",
            (owner, MONDAY - timedelta(weeks=3)),
        ).fetchone()[0]
        week = conn.execute(
            "INSERT INTO training_plan_weeks(plan_id,week_number) VALUES (%s,4) RETURNING id",
            (plan_id,),
        ).fetchone()[0]
        for day in (1, 3, 5):
            conn.execute(
                """INSERT INTO training_plan_workouts
                (week_id,day_of_week,sets,baseline_sets,reps,rir,baseline_rir,is_cardio,comment)
                VALUES (%s,%s,1,1,1,2,2,true,%s)""",
                (week, day, label),
            )
    return plan_id


def switched(s):
    rehearsal.ops.grant(s)
    s.api.activate_daily(s.owner, s.run.a, s.source.id, s.grant, rehearsal.lab.DAY)
    return s.run


def test_legacy_sql_fallback_is_absent_from_profile_previews(daily):
    db = switched(daily)
    legacy_block(db, None, "Unowned")
    service = PlanService(PostgresDal(db.pool))
    # Temporary compatibility evidence. The schema probes still require
    # these functions, though the live application uses exact-owner SQL.
    with db.pool.connection() as conn:
        day = conn.execute(
            "SELECT exercise_name FROM sp_plan_for_day(%s,%s::bigint)", (MONDAY, db.a)
        ).fetchall()
        week = conn.execute(
            "SELECT exercise_name FROM sp_plan_for_week(%s,%s::bigint)", (MONDAY, db.a)
        ).fetchall()
    assert day == [("Unowned",)]
    assert week == [("Unowned",)] * 3
    # Permanent safety contract for both switched and unswitched profiles.
    for owner in (db.a, db.b):
        assert not service.for_day(MONDAY.isoformat(), profile_id=owner)["rows"]
        assert not service.for_week(MONDAY.isoformat(), profile_id=owner)["rows"]


def test_r1_replace_legacy_cardio_on_switched_previews(daily, monkeypatch):
    db = switched(daily)
    legacy_block(db, db.a, "Old run")
    legacy_block(db, db.b, "Sibling run")
    dal = PostgresDal(db.pool)
    assert dal.get_workout_switch(db.a).first_day == rehearsal.lab.DAY
    assert dal.get_workout_switch(db.b) is None
    routine = dict(
        id=1,
        name="One run",
        days=[
            dict(id=1, name="Rest", weekday="Monday", rest=True, exercises=[]),
            dict(
                id=2,
                name="Run",
                weekday="Wednesday",
                rest=False,
                exercises=[dict(name="Running", targets=["Easy"])],
            ),
        ],
    )
    status = dict(state="current", routine_state="current", routine=routine)
    monkeypatch.setattr(
        PostgresDal,
        "jefit_status",
        lambda self, owner: status if owner == db.a else {"state": "unavailable"},
    )
    service = PlanService(dal)
    profile = SimpleNamespace(id=db.a)
    fixed, _ = plan(dal, profile, MONDAY, switched=True)
    assert not fixed["items"]
    calendar = Calendar(
        [
            dict(
                revision=1,
                effective=rehearsal.lab.DAY,
                grant_id=daily.grant,
                routine=routine,
            )
        ],
        [],
        MONDAY,
        True,
    )

    def evidence(self, profile, status, now):
        assert profile.id == db.a and profile.timezone == rehearsal.lab.ZONE
        return calendar.revisions, []

    monkeypatch.setattr(PostgresDal, "coach_evidence", evidence)
    days = calendar.week(MONDAY)
    assert days[0]["status"] == "rest"
    assert days[1]["status"] == "unknown"
    assert [day["date"] for day in days if dated_runs(day)] == [
        MONDAY + timedelta(days=2)
    ]
    sibling = service.for_week(MONDAY.isoformat(), profile_id=db.b)
    assert [r["exercise_name"] for r in sibling["rows"]] == ["Sibling run"] * 3
    assert sibling["current_routine"] is None
    with dal.coach_snapshot() as scoped:
        # An unswitched report with a real plan uses the existing snapshot.
        forecast, _ = plan(scoped, SimpleNamespace(id=db.b), MONDAY, switched=False)
        assert len(forecast["items"]) == 3

    # Pin the unbound trainer to the same switched owner.
    monkeypatch.setattr(dal, "get_default_profile_id", lambda: db.a)
    trainer = Orchestrator(
        container=build_stub_container(dal=dal, plan_service=object())
    )
    for phase in ("current", "stale", "rollback"):
        if phase == "rollback":
            stage(db, rollback=True)
            assert dal.get_workout_switch(db.a).rolled_back
            status.clear()
            status.update(state="unavailable")
        else:
            status["routine_state"] = phase
        week = service.for_week(MONDAY.isoformat(), profile_id=db.a)
        if phase == "current":
            assert week["current_routine"] == routine
        else:
            assert week["current_routine"] is None
        assert week["rows"] == []
        assert len(week["jefit_schedule"]) == 7
        for offset in range(7):
            day = MONDAY + timedelta(days=offset)
            preview = service.for_day(day.isoformat(), profile_id=db.a)
            assert not preview["rows"]
            (slot,) = preview["jefit_schedule"]
            assert slot == week["jefit_schedule"][offset]
            assert slot["date"] == day
            expected = days[offset]["status"] if phase == "current" else "unknown"
            assert slot["status"] == expected
            assert [entry["name"] for entry in slot["sessions"]] == (
                ["Run"] if expected == "scheduled" else []
            )
            assert (
                trainer._build_trainer_context(day)["today_session_type"]
                == {
                    "scheduled": "Run",
                    "rest": "Rest",
                    "unknown": "Schedule unknown",
                }[expected]
            )


def test_r2_reports_survive_plan_change_including_pre_upgrade_requests(daily):
    db = switched(daily)
    repo = CommandTargetRepository(db.pool)
    plan_id = legacy_block(db, db.a, "Obsolete")
    saved = []
    for operation in (
        "daily",
        "sync",
        "message",
        "message_preview",
        "message_resend",
        "morning-report",
        "morning_report_preview",
        "morning_report_send",
    ):
        fresh = target(db, profile=db.a, operation=operation)
        assert fresh.initial_plan_id is None
        old = historical_target(
            db, profile=db.a, operation=operation, initial_plan_id=plan_id
        )
        assert old.initial_plan_id == plan_id
        saved.extend([fresh, old])
    with db.pool.connection() as conn:
        conn.execute(
            "UPDATE training_plans SET is_active=false WHERE id=%s", (plan_id,)
        )
    for row in saved:
        assert repo.authorize_execution(row.id) == row
        with repo.execution(row.id) as (actual, _):
            assert actual == row
    stage(db, rollback=True)
    for row in saved:
        with pytest.raises(ConflictError), repo.execution(row.id):
            pytest.fail("Source authority was lost")


def test_retired_requests_cannot_be_created_or_replayed(daily):
    db = daily.run
    repo = CommandTargetRepository(db.pool)
    plan = legacy_block(db, db.b, "Historical")
    for op in (
        "plan",
        "generate_plan",
        "lets_begin",
        "lets-begin",
        "sunday_review",
        "weekly_calibration",
        "repair-plan-targets",
        "wger_week_replace",
        "strength_assessment",
        "plan_adjustment",
    ):
        prior = historical_target(db, profile=db.b, operation=op, initial_plan_id=plan)
        for attempt in (
            lambda: target(db, profile=db.b, operation=op),
            lambda: target(db, profile=db.b, operation=op, identity=prior.id),
            lambda: repo.authorize_execution(prior.id),
            lambda: execute_saved(prior),
        ):
            with pytest.raises(ConflictError) as exc:
                attempt()
            assert exc.value.code == "programming_retired"
        with pytest.raises(ConflictError, match="retired"), repo.execution(prior.id):
            pytest.fail("Retired command acquired execution")
        assert repo.get(prior.id) == prior
    with db.pool.connection() as conn:
        assert conn.execute("SELECT id FROM training_plans").fetchall() == [(plan,)]
        assert not conn.execute("SELECT FROM application_jobs").fetchall()


def test_switched_saved_resend_journals_once(daily, monkeypatch):
    db = switched(daily)
    actor = user(db, db.a, suffix="recipient")
    recipient(db, actor, db.a)
    repo = CommandTargetRepository(db.pool)

    # The rehearsal freezes date_in_zone independently of scheduled_targets(now=...).
    daily.today = date(2026, 10, 11)

    # Sunday 11 October, Europe/London is still on BST.
    def due(operation, hour, minute):
        now = datetime(2026, 10, 11, hour, minute, tzinfo=timezone.utc)
        return [
            row
            for row in scheduled_targets(operation, repository=repo, now=now)
            if row.profile_id == db.a
        ]

    for minute in (24, 25):
        with pytest.raises(ConflictError, match="retired"):
            due("sunday_review", 15, minute)
    assert not due("message_resend", 19, 29)
    (saved,) = due("message_resend", 19, 30)
    assert saved.local_date == daily.today
    assert saved.parameters == {"message_type": "plan"}
    assert due("message_resend", 19, 31) == [saved]
    sent = []
    dal = PostgresDal(db.pool)
    routine = dict(
        id=9,
        name="Approved",
        days=[
            dict(
                id=1,
                name="Run",
                weekday="Wednesday",
                exercises=[dict(name="Running", targets=["Easy"])],
            )
        ],
    )
    monkeypatch.setattr(
        PostgresDal,
        "jefit_status",
        lambda self, owner: dict(
            state="current", routine_state="current", routine=routine
        ),
    )
    monkeypatch.setattr(
        PostgresDal,
        "coach_evidence",
        lambda *_: (
            [dict(revision=1, effective=MONDAY, grant_id=daily.grant, routine=routine)],
            [],
        ),
    )

    def deliver(body):
        repo.deliver(
            saved,
            body,
            message_key="plan",
            sender=lambda text, **kw: sent.append(text) or True,
            bot_identity=lambda: "99",
        )
        return True

    def fake():
        return SimpleNamespace(
            weekly_plan_message_builder=provide_weekly_plan_message_builder(
                reader_source=dal, renderer=None, voice_source=None
            ),
            send_telegram_message=deliver,
            close=lambda: None,
        )

    monkeypatch.setattr("pete_e.application.orchestrator.Orchestrator", fake)
    for _ in range(2):
        with repo.execution(saved.id):
            execute_saved(saved)
    (body,) = sent
    assert body.startswith("JEFIT · Week of 2026-10-12")
    assert "Wed 14 Oct · Run" in body and "Running · 1 set" in body
    assert body.count("Schedule unknown") == 6


def test_pre_upgrade_daily_retry_after_plan_retirement_sends_once(daily, monkeypatch):
    from pete_e.application.jobs import ApplicationJobService
    from pete_e.application.profile_commands import run_target
    from pete_e.infrastructure.job_repository import PostgresApplicationJobRepository

    db = switched(daily)
    actor = user(db, db.a, suffix="morning")
    recipient(db, actor, db.a)
    plan_id = legacy_block(db, db.a, "Old plan")
    saved = historical_target(
        db,
        profile=db.a,
        operation="daily",
        initial_plan_id=plan_id,
        parameters={"days": 3, "retries": 3},
    )
    repo = CommandTargetRepository(db.pool)
    syncs, sent = [], []

    def sync(**params):
        syncs.append(params)
        if len(syncs) == 1:
            raise RuntimeError("synthetic outage before sending")
        return SimpleNamespace(success=True)

    def deliver(body):
        repo.deliver(
            saved,
            body,
            message_key="morning",
            sender=lambda text, **kw: sent.append(text) or True,
            bot_identity=lambda: "99",
        )
        return True

    monkeypatch.setattr("pete_e.application.sync.run_sync_with_retries", sync)
    monkeypatch.setattr(
        "pete_e.application.orchestrator.Orchestrator",
        lambda: SimpleNamespace(
            build_daily_summary_message=lambda **kw: "Morning report",
            telegram_client=SimpleNamespace(send_message=deliver),
            close=lambda: None,
        ),
    )
    service = ApplicationJobService(
        PostgresApplicationJobRepository(db.pool), start_recovery=False
    )
    try:
        with pytest.raises(RuntimeError, match="synthetic outage"):
            run_target(saved, job_service=service)
        assert not sent
        with db.pool.connection() as conn:
            conn.execute(
                "UPDATE training_plans SET is_active=false WHERE id=%s", (plan_id,)
            )
        assert run_target(saved, job_service=service).sent
        assert run_target(saved, job_service=service).status == "succeeded"
        assert syncs == [saved.parameters] * 2 and sent == ["Morning report"]
        with db.pool.connection() as conn:
            assert conn.execute(
                "SELECT id,is_active FROM training_plans"
            ).fetchall() == [(plan_id, False)]
            assert conn.execute(
                "SELECT status FROM profile_command_deliveries WHERE target_id=%s",
                (saved.id,),
            ).fetchall() == [("sent",)]
    finally:
        service.close(wait=True)
