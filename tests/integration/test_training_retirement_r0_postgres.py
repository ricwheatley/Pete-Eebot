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
from tests.integration.test_profile_commands_integration import recipient, target, user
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


def test_r2_replace_active_plan_dependency_on_switched_retry(daily):
    db = switched(daily)
    repo = CommandTargetRepository(db.pool)
    plan_id = legacy_block(db, db.a, "Obsolete")
    saved = [
        target(db, profile=db.a, operation=op)
        for op in ("daily", "morning_report_preview", "message_resend", "sunday_review")
    ]
    sync = target(db, profile=db.a, operation="sync")
    for row in saved:
        assert row.initial_plan_id == plan_id
        with repo.execution(row.id):
            pass
    with db.pool.connection() as conn:
        conn.execute(
            "UPDATE training_plans SET is_active=false WHERE id=%s", (plan_id,)
        )
    for row in saved:
        with pytest.raises(ConflictError) as error, repo.execution(row.id):
            pytest.fail("unexpected retry dispatch")
        assert error.value.code == "command_plan_changed"
    assert sync.initial_plan_id is None
    with repo.execution(sync.id):
        pass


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

    assert not due("sunday_review", 15, 24)
    (review,) = due("sunday_review", 15, 25)
    assert not due("message_resend", 19, 29)
    (saved,) = due("message_resend", 19, 30)
    assert saved.local_date == daily.today
    assert review.id != saved.id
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
