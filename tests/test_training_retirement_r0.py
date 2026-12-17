"""Characterisation only. Replace temporary R1/R2 expectations in the fixing PR."""

from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from pete_e.application.coach_approvals import Move, Substitute, validate_event
from pete_e.application.coach_sessions import dated_runs
from pete_e.domain.coach_calendar import Calendar
from pete_e.domain.command_target import CommandTarget, target_scope
from tests import test_coach_adapter as endpoint
from tests import test_coach_reports as reports
from tests.test_sunday_review import build_orchestrator

adapter = endpoint.adapter
local_clock = reports.local_clock
pytestmark = pytest.mark.contract


def test_r1_replace_false_deload_for_unknown_routine(adapter):
    client, data = adapter
    data.jefit_status = lambda profile_id: {"state": "unavailable"}
    response = client.get(endpoint.READ)
    assert response.status_code == 200
    state = response.json()
    assert state["date"] == endpoint.DAY
    assert not {"plan_context", "next_seven", "readiness_reasons"} & state.keys()
    # Current worker requires boolean. Coordinate schema changes before changing this assertion.
    assert state["summary"]["deload_due"] is False


@pytest.mark.parametrize("kind", ["morning", "weekly"])
def test_stale_routine_with_prior_dates_cannot_supply_intensity(kind):
    class Stale(reports.RunMorning):
        def jefit_status(self, profile_id):
            return dict(super().jefit_status(profile_id), routine_state="stale")

    result = reports.example(kind, Stale())
    assert len(result["next_seven"]) == 7
    for day in result["next_seven"]:
        assert day["jefit"]["status"] == "unknown"
        assert not day["items"] and not dated_runs(day["jefit"])
    confidence = result["decision_confidence"]
    assert "unknown_prescription" in confidence["reasons"]
    assert confidence["withhold_intensity"]
    assert confidence["run_guidance"] == "not_applicable"


def test_moved_and_substituted_run_cannot_supply_run_guidance():
    source = reports.RunMorning()
    day = reports.TODAY
    revisions, _ = source.coach_evidence(
        reports.PROFILE, source.jefit_status(reports.PROFILE.id), reports.NOW
    )
    events = []
    original = Calendar(revisions, events, day, True).day(day)
    (run,) = dated_runs(original)
    args = dict(session_id=run["session_id"], original=day, revision=run["revision"])
    tomorrow = day + timedelta(days=1)
    for change in (
        Move(kind="move", to=tomorrow, **args),
        Substitute(kind="substitute", replacement="Bike", **args),
    ):
        events.append(validate_event(change, day, revisions, events, True))
    source.coach_evidence = lambda *_: (revisions, events)
    report = reports.example("morning", source)
    before, after = [item["jefit"] for item in report["next_seven"][:2]]
    assert not dated_runs(before) and not dated_runs(after)
    assert before["moved_out"] == after["sessions"]
    (moved,) = after["sessions"]
    assert moved["session_id"] == run["session_id"] and moved["substitution"] == "Bike"
    assert report["decision_confidence"]["run_guidance"] == "not_applicable"


@pytest.mark.parametrize("phase", ["jefit", "offline", "rollback", None])
def test_sunday_four_week_boundary(monkeypatch, phase):
    # The fourth Sunday is also the last day of the month.
    sunday = date(2026, 5, 31)
    actor = {"workout_phase": phase + ":2026-05-04"} if phase else {}
    target = CommandTarget(
        "synthetic", 20, actor, "sunday_review", {}, "Europe/London", sunday, {}, ()
    )
    attempts = []
    with target_scope(target):
        orch = build_orchestrator()

        def active(owner):
            assert owner == 20
            return dict(id=11, profile_id=owner, start_date=date(2026, 5, 4), weeks=4)

        def calibration(day, *, profile_id):
            attempts.append(("calibrate", day, profile_id))
            return SimpleNamespace(validation=None)

        def rollover(day, **kwargs):
            attempts.append(("rollover", day))

        monkeypatch.setattr(
            orch.dal, "get_active_plan_for_profile", active, raising=False
        )
        monkeypatch.setattr(orch, "run_weekly_calibration", calibration)
        monkeypatch.setattr(orch, "run_cycle_rollover", rollover)
        monkeypatch.setattr(
            orch, "send_telegram_message", lambda *_: pytest.fail("unexpected send")
        )
        result = orch.run_end_to_end_week()
    if phase:
        assert attempts == [] and not result.rollover_triggered
    else:
        # Temporary R2 evidence for profiles without a source fence.
        assert attempts == [("calibrate", sunday, 20), ("rollover", sunday)]
        assert result.rollover_triggered
