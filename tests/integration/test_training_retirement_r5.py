"""Rehearse a switched owner's last block Sunday and the next local morning."""

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from psycopg.types.json import Jsonb
import pytest

from pete_e.application import coach_reports, dated_training
from pete_e.application.api_services import PlanService
from pete_e.application.coach_approvals import Schedule, validate_event
from pete_e.application.composition import provide_metrics_service
from pete_e.domain.auth import AuthenticatedPrincipal
from pete_e.infrastructure import schema_migrations
from pete_e.infrastructure.postgres_dal import PostgresDal
from pete_e.infrastructure.strength_programme_repository import (
    PostgresStrengthProgrammeRepository,
)
from tests.integration import test_training_retirement_r0_postgres as audit
from tests.integration import test_training_retirement_r3 as migration
from tests.integration.test_workout_switch import snapshot

pytestmark = [
    pytest.mark.integration,
    pytest.mark.parametrize("runtime", [migration.R2], indirect=True),
]
runtime = audit.runtime
prepared = audit.prepared
daily = audit.daily

SUNDAY = date(2026, 10, 11)
MONDAY = SUNDAY + timedelta(days=1)
ZONE = "Europe/London"
TABLES = (
    migration.UNCHANGED + migration.STATE + ("training_blocks", "training_retirements")
)


def prescription(conn, daily, effective, kg):
    routine = dict(
        id=9,
        name="Synthetic",
        days=[
            dict(
                id=1,
                name="Lift",
                week=1,
                weekday="Monday",
                exercises=[dict(name="Squat", targets=[f"5 reps · {kg} kg"] * 3)],
            ),
            dict(
                id=2,
                name="Run",
                week=4,
                weekday="Sunday",
                exercises=[dict(name="Running", targets=["Easy"])],
            ),
        ],
    )
    captured = datetime.combine(effective, datetime.min.time(), timezone.utc)
    revision = conn.execute(
        """INSERT INTO coach_prescriptions(profile_id,grant_id,zone,effective,captured,routine)
           VALUES (%s,%s,%s,%s,%s,%s) RETURNING revision""",
        (daily.run.a, daily.grant, ZONE, effective, captured, Jsonb(routine)),
    ).fetchone()[0]
    return dict(revision=revision, routine=routine, effective=effective)


def retired_block(daily):
    db = migration.activated(daily)
    plan = audit.legacy_block(db, db.a, "Old run")
    audit.legacy_block(db, db.b, "Sibling run")
    with db.pool.connection() as conn:
        episode, _ = migration.episode(conn, db.a, plan)
        conn.execute(
            "INSERT INTO training_cycle(start_date,current_week,current_block) VALUES ('2026-09-14',4,1)"
        )
        original = prescription(conn, daily, audit.MONDAY, 70)
        mapping = Schedule(
            kind="schedule",
            revision=original["revision"],
            effective=audit.MONDAY,
            anchor=MONDAY - timedelta(weeks=4),
            weeks=4,
            offsets={"1": 0, "2": 27},
            rest_offsets=[1],
        )
        event = validate_event(mapping, audit.MONDAY, [original], [], True)
        conn.execute(
            """INSERT INTO coach_approvals(request_id,profile_id,zone,actor,recorded,document)
              VALUES (gen_random_uuid(),%s,%s,'synthetic','2026-10-05 08:00+00',%s)""",
            (db.a, ZONE, Jsonb(event)),
        )
        # Only the targets change. Monday's revision must not leak into Sunday's preview.
        changed = prescription(conn, daily, MONDAY, 75)
        device = conn.execute(
            """INSERT INTO "Device"(name) VALUES ('Watch') RETURNING device_id"""
        ).fetchone()[0]
        conn.execute(
            """INSERT INTO "DailySleepSummary"(profile_id,device_id,date,sleep_start,sleep_end,
            total_sleep_hrs,core_hrs,deep_hrs,rem_hrs,awake_hrs)
            VALUES (%s,%s,'2026-10-11','2026-10-10 22:30','2026-10-11 05:30',7,4,1,1.5,0.5)""",
            (db.a, device),
        )
    assert schema_migrations.upgrade_database(db.dsn).compatible
    return db, plan, episode, original, changed


def test_retired_block_boundary_reads_and_archive(daily, monkeypatch):
    db, plan, episode, original, changed = retired_block(daily)
    before = snapshot(db.dsn, TABLES)
    assert len(before["training_retirements"]) == 1
    history = PostgresStrengthProgrammeRepository(db.pool)
    assert history.get_active_for_profile(db.a) is None
    assert (
        history.get_for_profile(db.a, episode).stage(1).generated_training_plan_id
        == plan
    )
    assert history.get_for_profile(db.b, episode) is None

    dal = PostgresDal(db.pool)
    service = provide_metrics_service(dal=dal)
    access = dict(
        profile_id=db.a,
        principal=AuthenticatedPrincipal.for_machine(
            "synthetic",
            auth_scheme="api_key",
            scopes=("coach_report:read", "coach_state:read"),
        ),
    )
    build = coach_reports.build_report

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz)

    def status(self, owner):
        assert owner == db.a
        return dict(
            state="current",
            synced=instant,
            through=today,
            coverage="partial",
            fresh_seconds=172800,
            routine_state="current",
            routine_synced=instant,
            routine=revision["routine"],
            grant_id=daily.grant,
            zone=ZONE,
        )

    monkeypatch.setattr(dated_training, "datetime", Clock)
    monkeypatch.setattr(
        coach_reports, "build_report", lambda *args: build(*args, now=instant)
    )
    monkeypatch.setattr(PostgresDal, "jefit_status", status)
    for today, slot, revision, kg in (
        (SUNDAY, time(20, 30), original, 70),
        (MONDAY, time(5, 40), changed, 75),
    ):
        instant = datetime.combine(today, slot, ZoneInfo(ZONE))
        daily.today = today
        state = service.bound_coach_state(today.isoformat(), **access)
        assert state["summary"]["deload_due"] is False
        morning = service.bound_coach_report("morning", **access)
        weekly = service.bound_coach_report("weekly", **access)
        assert morning["local_date"] == weekly["local_date"] == today
        assert morning["next_seven"] == weekly["next_seven"]
        assert not any(d["items"] for d in morning["next_seven"])
        assert not morning["morning"]["fixed_plan"]["items"]
        assert morning["morning"]["adaptive_suggestion"] is None
        assert morning["morning"]["overnight"]["date"] == SUNDAY
        assert morning["morning"]["rolling"]["end"] == today
        completed = weekly["weekly"]["completed"]
        assert completed["recovery"]["end"] == completed["end"]
        assert not completed["current_plan_view"]["items"]
        assert not weekly["weekly"]["upcoming"]["items"]
        if today == SUNDAY:
            assert morning["next_seven"][0]["jefit"]["sessions"][0]["name"] == "Run"
        else:
            assert completed["end"] == SUNDAY
            assert completed["jefit"][-1]["revision"] == original["revision"]
        monday, rest, missing = [
            day["jefit"] for day in morning["next_seven"] if day["date"] >= MONDAY
        ][:3]
        assert rest["status"] == "rest" and missing["status"] == "unknown"
        (lift,) = monday["sessions"]
        assert lift["scheduled"] == MONDAY
        assert lift["revision"] == revision["revision"]
        assert lift["exercises"][0]["targets"] == [f"3 × 5 reps · {kg} kg"]
        preview = PlanService(dal).for_day(MONDAY.isoformat(), profile_id=db.a)
        assert not preview["rows"]
        assert preview["jefit_schedule"][0]["sessions"] == [lift]
        assert preview["jefit_schedule"][0]["provisional"] is (today == SUNDAY)
        assert snapshot(db.dsn, TABLES) == before
    daily.send.assert_not_called()
