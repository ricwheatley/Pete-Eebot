"""Cross-channel authority and date boundaries for R1."""

from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from pete_e.application.api_services import MetricsService, PlanService
from pete_e.application.composition import provide_weekly_plan_message_builder
from pete_e.application.dated_training import read_training
from pete_e.application.orchestrator import Orchestrator
from pete_e.domain.french_trainer import compose_daily_message
from pete_e.domain.workout_switch import WorkoutSwitch
from tests.test_coach_reports import DAY, NOW, PROFILE, TODAY, RunMorning

pytestmark = pytest.mark.contract


class Source(RunMorning):
    def get_default_profile_id(self):
        return PROFILE.id

    def get_active_plan(self):
        pytest.fail("legacy plan read")

    def get_plan_week(self, *_):
        pytest.fail("legacy week read")

    def get_plan_for_day_for_profile(self, *_):
        pytest.fail("legacy day read")


def test_local_midnight_and_both_sides_of_cutover():
    source = Source()
    zone = ZoneInfo(PROFILE.timezone)
    boundary = datetime.combine(TODAY, datetime.min.time(), zone)
    source.get_workout_switch = lambda owner: WorkoutSwitch(
        owner, boundary, PROFILE.timezone
    )
    # 23:00 UTC on Sunday is Monday in London.
    training = read_training(
        source, PROFILE.id, now=NOW.replace(hour=23, minute=0) - DAY
    )
    assert training.calendar.today == TODAY
    assert not training.day(TODAY)["provisional"]
    assert training.day(TODAY + 4 * DAY)["provisional"]
    preview = PlanService(source).for_week(
        (TODAY - 3 * DAY).isoformat(), profile_id=PROFILE.id
    )
    before = preview["jefit_schedule"][:3]
    # Friday would otherwise have a dated lift from an earlier revision.
    assert all(
        d["status"] == "unknown" and not d["sessions"] and d["revision"] is None
        for d in before
    )
    assert preview["jefit_schedule"][3]["sessions"][0]["name"] == "Long Run"
    assert not preview["rows"]


@pytest.mark.parametrize(
    "condition",
    ["stale", "outage", "rollback", "wrong_zone", "wrong_profile", "disconnected"],
)
def test_unusable_authority_never_restores_a_plan_or_invents_rest(condition):
    source = Source()
    status = source.jefit_status(PROFILE.id)
    if condition == "rollback":
        switch = source.get_workout_switch(PROFILE.id)
        source.get_workout_switch = lambda _: replace(switch, rolled_back=True)
    elif condition == "stale":
        status["routine_state"] = "stale"
    elif condition == "disconnected":
        status["state"] = "disconnected"
    elif condition == "wrong_zone":
        status["zone"] = "Asia/Tokyo"
    elif condition == "wrong_profile":
        status["profile_id"] = 51

    def load(owner):
        if condition == "outage":
            raise TimeoutError
        return status

    source.jefit_status = load
    week = PlanService(source).for_week(TODAY.isoformat(), profile_id=PROFILE.id)
    assert week["current_routine"] is None and not week["rows"]
    assert all(
        d["status"] == "unknown" and not d["sessions"] for d in week["jefit_schedule"]
    )
    orch = Orchestrator.__new__(Orchestrator)
    orch.dal = source
    context = orch._build_trainer_context(TODAY)
    assert "Schedule unknown" in compose_daily_message({}, context)
    text = provide_weekly_plan_message_builder(
        reader_source=source, renderer=None, voice_source=None
    ).build_message(target_date=TODAY)
    assert "unavailable" in text and text.count("Schedule unknown") == 7


def test_trainer_and_morning_report_follow_dated_evidence_without_voice():
    orch = Orchestrator.__new__(Orchestrator)
    orch.dal = Source()
    context = orch._build_trainer_context(TODAY)
    assert context == {"jefit": True, "today_session_type": "Long Run"}
    fallback = compose_daily_message({"steps": {"value": 100}}, context)
    assert "Long Run" in fallback and "On y va fort" not in fallback
    orch.trainer_message_workflow = SimpleNamespace(
        build_message_context=lambda _: SimpleNamespace(
            context=context, fallback_message=fallback
        )
    )
    assert orch.build_trainer_message(TODAY) == fallback
    assert "Long Run" in orch._build_morning_training_guidance(
        report_date=TODAY - DAY,
        action_date=TODAY,
        resolved_profile=PROFILE,
    )


def test_console_separates_observations_and_cycle_from_dates(monkeypatch):
    from pete_e.application import api_services

    source = Source()
    resolver = SimpleNamespace(resolve_profile=lambda *args, **kwargs: PROFILE)
    metrics = MetricsService(source, profile_service=resolver)
    monkeypatch.setattr(
        api_services,
        "read_training",
        lambda dal, owner: read_training(dal, owner, now=NOW),
    )
    view = metrics.training_dashboard(
        principal=object(), target_date=TODAY - timedelta(days=1), include_plan=True
    )
    assert view["today"] == TODAY
    assert view["next_seven"] == view["week"]
    assert view["week"][0]["sessions"][0]["name"] == "Long Run"
    assert view["week"][1]["status"] == "unknown"
    assert view["routine"]["name"] == "Base"
    assert all(session["date"] < TODAY for session in view["sessions"])


@pytest.mark.parametrize("phase", ["offline", "rollback", "jefit"])
def test_weekly_command_never_selects_legacy_without_authority(phase):
    from pete_e.domain.command_target import CommandTarget, target_scope

    source = Source()
    source.get_workout_switch = lambda _: None
    target = CommandTarget(
        "synthetic",
        PROFILE.id,
        {"workout_phase": phase + ":2026-05-04"},
        "message_preview",
        {},
        PROFILE.timezone,
        TODAY,
        {},
        (),
    )
    builder = provide_weekly_plan_message_builder(
        reader_source=source, renderer=None, voice_source=None
    )
    with target_scope(target):
        assert "unavailable" in builder.build_message()
