"""Stable, entirely synthetic examples of the production report projection."""

import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.encoders import jsonable_encoder

from pete_e.application.api_services import MetricsService
from pete_e.application.coach_reports import build_report
from pete_e.domain.profile import UserProfile
from pete_e.domain.running_planner import RunningGoal
from pete_e.domain.workout_evidence import CompletedWorkout, ObservedSet, SavedActivity
from pete_e.domain.workout_switch import WorkoutSwitch

pytestmark = pytest.mark.contract
NOW = datetime.fromisoformat("2026-06-15T06:30:00+00:00")
TODAY = date(2026, 6, 15)
DAY = timedelta(days=1)
PROFILE = UserProfile(
    20, "synthetic", "Private athlete", goal_weight_kg=76, timezone="Europe/London"
)
GOAL = RunningGoal("Autumn 10K", date(2026, 10, 11), "00:52:00")
EXAMPLES = Path(__file__).resolve().parents[1] / "integrations/chatgpt/examples"


class Source:
    empty = False
    lag = 0
    switched = True

    def get_workout_switch(self, profile_id):
        assert profile_id == 20
        if self.switched:
            return WorkoutSwitch(20, datetime(2025, 1, 1, tzinfo=timezone.utc), PROFILE.timezone)

    def get_health_history_for_profile(
        self, profile_id, start, end, *, timezone_name, include_sleep_times
    ):
        assert profile_id == 20 and timezone_name == PROFILE.timezone and include_sleep_times
        if self.empty:
            return []
        return [
            dict(
                date=TODAY - i * DAY,
                weight_kg=79.5 if i < 8 else 80,
                steps=8000 if i else None,
                hr_resting=56 if i < 7 else 50,
                hrv_sdnn_ms=49 if i < 7 else 57,
                sleep_start=NOW - i * DAY - timedelta(hours=8),
                sleep_end=NOW - i * DAY - timedelta(hours=1),
                sleep_total_minutes=420,
                sleep_asleep_minutes=390,
                sleep_awake_minutes=30,
                sleep_deep_minutes=60,
                sleep_core_minutes=245,
                sleep_rem_minutes=85,
            )
            for i in range(self.lag, 30)
            if start <= TODAY - i * DAY <= end
        ]

    def jefit_status(self, profile_id):
        assert profile_id == 20
        if self.empty:
            return dict(state="not configured")
        exercise = dict(name="Squat", exercise_id="squat", targets=["5 reps · 70 kg"] * 3)
        return dict(
            state="current",
            synced=NOW - timedelta(hours=1),
            through=TODAY - DAY,
            coverage="partial",
            fresh_seconds=172800,
            routine_state="current",
            routine_synced=NOW - timedelta(hours=2),
            routine=dict(
                id=9,
                name="Base",
                days=[
                    dict(
                        id=1,
                        name="Lower",
                        weekday="Friday",
                        week=1,
                        rest=False,
                        exercises=[exercise],
                    ),
                    dict(id=2, name="Rest", weekday="Monday", week=1, rest=True, exercises=[]),
                ],
            ),
        )

    def coach_evidence(self, profile, status, now):
        assert profile.id == 20
        if self.empty:
            return [], []
        revisions = [
            dict(
                grant_id=UUID(int=1),
                revision=1,
                effective=TODAY - 20 * DAY,
                routine=status["routine"],
            )
        ]
        events = [
            dict(
                kind="targets",
                effective="2026-06-01",
                ranges={"calories_est": [2000, 2300], "protein_g": [110, 140]},
            ),
            dict(kind="priority", priority="Autumn 10K"),
            dict(kind="benchmark", date="2026-05-01", metric="5 km", value=1650, unit="s"),
            dict(kind="delivery", by="07:00"),
            dict(
                kind="complete",
                date="2026-06-14",
                complete=True,
                snapshot={"meals_logged": 3},
                recorded=NOW - DAY / 4,
            ),
            dict(kind="wear", date="2026-06-15", wear="full"),
            dict(kind="check_in", date="2026-06-15", check_in="well"),
        ]
        return revisions, events

    def approved_jefit_history(self, window):
        assert window.profile_id == 20
        workouts = []
        for i, kg in [(3, 70), (10, 65)]:
            if self.empty or not window.start <= TODAY - i * DAY <= window.cutoff:
                continue
            sets = tuple(
                ObservedSet("squat", "weight_and_reps", 5, Decimal(kg), None, "log", str(n), "work")
                for n in range(3)
            )
            workouts.append(
                CompletedWorkout(20, UUID(int=1), UUID(int=2), str(i), NOW - i * DAY, sets)
            )
        return SavedActivity(window, saved=tuple(workouts)) if workouts else None

    def get_recent_running_workouts_for_profile(self, profile_id, *, days, end_date):
        assert profile_id == 20
        if self.empty:
            return []
        # Two different UUIDs and one replay, near a Sunday/Monday boundary.
        first = dict(
            workout_id="one",
            start_time=datetime(2026, 6, 7, 23, 5),
            total_distance_km=5,
            duration_sec=1650,
            pace_min_per_km=5.5,
        )
        return [
            first,
            dict(first),
            dict(first, workout_id="two", start_time=datetime(2026, 6, 7, 22, 5)),
            dict(first, workout_id="three", start_time=datetime(2026, 6, 8, 16, 5)),
        ]

    def coach_other_workouts(self, profile_id, zone, start, end):
        assert profile_id == 20 and zone == PROFILE.timezone
        if not self.empty and start <= TODAY - 2 * DAY <= end:
            return [dict(date=TODAY - 2 * DAY, start=NOW - 2 * DAY, activity="HIIT", seconds=2700)]
        return []

    def coach_source_syncs(self, profile_id):
        assert profile_id == 20
        if self.empty:
            return {}
        return {
            "metrics": (
                "stale data" if self.lag else "current",
                NOW - timedelta(minutes=5),
                TODAY - self.lag * DAY,
                10,
            ),
            "wger": ("available", NOW - timedelta(hours=1)),
            "workouts": ("current", NOW - timedelta(minutes=20)),
        }

    def coach_nutrition_days(self, profile_id, start, end):
        assert profile_id == 20
        if self.empty:
            return []
        return [
            dict(
                date=TODAY - i * DAY,
                meals_logged=3,
                protein_g=120 + i,
                carbs_g=210,
                fat_g=70,
                alcohol_g=0,
                fiber_g=None,
                calories_est=1950 + 4 * i,
                last_meal=NOW - i * DAY + timedelta(hours=12),
                last_logged=NOW - i * DAY + timedelta(hours=13),
            )
            for i in range(14, 0, -1)
            if i != 2
        ]

    def get_plan_week_reference_for_profile(self, profile_id, start):
        assert profile_id == 20 and start.weekday() == 0
        return None if self.empty else {"week_number": 1}

    def get_plan_for_week_for_profile(self, profile_id, start):
        assert profile_id == 20
        return [], [
            dict(
                workout_date=start,
                day_of_week=1,
                exercise_name="Easy run",
                is_cardio=True,
                details={
                    "session_type": "easy",
                    "steps": [{"duration_minutes": 30, "speed_kph": 9}],
                },
            )
        ]

    def coach_reported_strength(self, profile_id, start, end):
        assert profile_id == 20
        return []


def example(kind, data=None, now=NOW):
    source = data or Source()
    return jsonable_encoder(
        build_report(
            source, PROFILE, GOAL, kind, MetricsService(source)._derive_coach_state, now=now
        )
    )


@pytest.fixture(autouse=True)
def local_clock(monkeypatch):
    monkeypatch.setattr("pete_e.application.profile_workouts.date_in_zone", lambda zone: TODAY)
    monkeypatch.setattr(
        "pete_e.application.api_services.alerts.emit_stale_ingest_if_needed",
        lambda **kwargs: pytest.fail("unexpected notification"),
    )


@pytest.mark.parametrize("kind", ["morning", "weekly"])
def test_examples(kind):
    assert example(kind) == json.loads((EXAMPLES / f"{kind}.json").read_text(encoding="utf-8"))


def test_morning_and_late_delivery():
    data = Source()
    data.lag = 4
    first = example("morning", data)
    assert first["morning"]["overnight"]["coverage"] == "stale"
    assert first["morning"]["pete"]["readiness_reasons"] == ["low_data_reliability"]
    assert first["sources"]["apple_health"]["last_success"][:10] == "2026-06-15"
    data.lag = 0
    result = example("morning", data)["morning"]
    assert result["overnight"]["start"] == "2026-06-14T23:30:00+01:00"
    assert result["overnight"]["classified_minutes"] == 420
    assert result["pete"]["summary"]["readiness_state"] == "red"
    assert result["pete"]["derived"]["sleep_debt_7d_minutes"] == 210
    assert result["fixed_plan"]["items"] == []
    assert result["adaptive_suggestion"] is None
    assert result["baseline"]["metrics"][0]["n"] == 28
    data.switched = False
    assert example("morning", data)["decision_confidence"]["run_guidance"] == "ease_off"


def test_week_rollover_and_deduplication():
    before = example("weekly", now=datetime(2026, 6, 14, 22, 59, tzinfo=timezone.utc))["weekly"]
    after = example("weekly", now=datetime(2026, 6, 14, 23, 0, tzinfo=timezone.utc))["weekly"]
    assert before["completed"]["end"] == "2026-06-07"
    assert before["upcoming"]["start"] == "2026-06-15"
    assert after["completed"]["end"] == "2026-06-14"
    assert after["prior"]["recorded"]["run_km"] == 5
    assert after["completed"]["recorded"]["run_km"] == 10
    assert after["completed"]["recorded"]["run_seconds"] == 3300
    assert after["completed"]["recorded"]["volume_kg"] == 1050
    assert after["progression"][0]["prior_best_kg"] == 65
    assert after["progression"][0]["best_kg"] == 70
    nutrition = after["completed"]["nutrition"]
    assert nutrition["unlogged_days"] == 1 and nutrition["shortfall"] is None
    assert nutrition["logged_day_averages"]["avg_alcohol_g"] == 0
    assert nutrition["logged_day_averages"]["avg_fiber_g"] is None


def test_sparse_missing_and_rest_are_different():
    data = Source()
    data.empty = True
    result = example("morning", data)["morning"]
    assert result["fixed_plan"]["status"] == "missing"
    assert result["overnight"] is None
    assert result["recent"]["run_km"] is None
    assert all(m["n"] == 0 and m["mean"] is None for m in result["rolling"]["metrics"])
    assert example("weekly", data)["weekly"]["completed"]["recorded"]["strength_sets"] is None
    data.empty = False
    data.switched = False
    data.get_plan_for_week_for_profile = lambda *_: ([], [])
    assert example("morning", data)["morning"]["fixed_plan"]["status"] == "rest"


def test_rescheduled_and_substituted_work_is_not_an_inferred_match():
    data = Source()
    data.coach_reported_strength = lambda *_: [
        dict(
            scheduled=TODAY - 5 * DAY,
            performed_on=TODAY - 4 * DAY,
            status="completed",
            name="Row",
            sets=3,
            reps=8,
            target_weight_kg=30,
        )
    ]
    completed = example("weekly", data)["weekly"]["completed"]
    assert completed["reported_outcomes"][0]["performed_on"] == "2026-06-11"
    assert completed["recorded"]["strength"][0]["exercises"][0]["name"] == "Squat"
    assert all(row["adherence"] == "unknown" for row in completed["by_discipline"])


def test_old_observation_does_not_extend_coach_state_or_trigger_an_alert():
    source = Source()
    source.get_health_history_for_profile = lambda *args, **kwargs: [
        {"date": TODAY - 42 * DAY, "weight_kg": 81}
    ]
    morning = example("morning", source)["morning"]
    assert morning["pete"]["data_quality"]["last_sync_at"] is None
    assert morning["pete"]["summary"]["data_reliability_flag"] == "low"


@pytest.mark.parametrize(
    "wear,lag,deadline,expected",
    [
        (None, 1, "08:00", "pending"),
        (None, 1, "07:00", "delayed"),
        (None, 1, None, "missing"),
        ("partial", 0, "07:00", "partial_wear"),
        (None, 0, None, "observed"),
        ("full", 0, "07:00", "full"),
    ],
)
def test_coverage_is_independent_of_ingest(wear, lag, deadline, expected):
    data = Source()
    data.lag = lag
    if lag:
        data.coach_source_syncs = lambda *_: {"metrics": ("current", NOW - timedelta(hours=1))}
    revisions, _ = data.coach_evidence(PROFILE, data.jefit_status(20), NOW)
    events = []
    if wear:
        events.append(dict(kind="wear", date=TODAY.isoformat(), wear=wear))
    if deadline:
        events.append(dict(kind="delivery", by=deadline))
    data.coach_evidence = lambda *_: (revisions, events)
    result = example("morning", data)
    assert result["sleep_delivery"]["status"] == expected
    if expected != "full":
        assert result["decision_confidence"]["withhold_intensity"]
        assert result["morning"]["adaptive_suggestion"] is None
    assert result["sources"]["dropbox"]["status"] == "unverified"
    assert result["sources"]["withings"]["last_success"] is None


def test_stale_ingest_even_with_new_observations_and_owner_cautions():
    data = Source()
    data.switched = False
    first = example("morning", data)
    assert first["decision_confidence"]["run_guidance"] == "ease_off"
    feeds = data.coach_source_syncs(20)
    data.coach_source_syncs = lambda *_: dict(feeds, metrics=("current", NOW - 2 * DAY, TODAY, 11))
    result = example("morning", data)
    assert result["morning"]["pete"] == first["morning"]["pete"]
    assert result["sources"]["apple_health"]["observed_date"] == TODAY.isoformat()
    assert "apple_health_unverified" in result["decision_confidence"]["reasons"]
    assert result["morning"]["adaptive_suggestion"] is None
    revisions, events = data.coach_evidence(PROFILE, data.jefit_status(20), NOW)
    events.extend(
        [
            dict(kind="restriction", start="2026-06-15", end="2026-06-15", restriction="No impact"),
            dict(kind="restriction", start="2026-05-10", end="2026-05-11", restriction="Expired"),
        ]
    )
    data.coach_evidence = lambda *_: (revisions, events)
    result = example("morning", data)
    assert (
        len(result["constraints"]) == 1
        and "owner_caution" in result["decision_confidence"]["reasons"]
    )


def test_goals_and_complete_days_invalidate_on_late_logging():
    data = Source()
    result = example("weekly", data)
    completed = result["weekly"]["completed"]["nutrition"]
    assert completed["shortfall"] is None and completed["unlogged_days"] == 1
    assert completed["complete_dates"] == ["2026-06-14"]
    assert [c["status"] for c in completed["comparisons"] if c["metric"] == "calories_est"] == [
        "unknown"
    ] * 6 + ["below"]
    assert result["goals"]["benchmarks"][0]["unit"] == "s"
    meals = data.coach_nutrition_days(20, None, None)
    meals[-1]["last_logged"] = NOW
    data.coach_nutrition_days = lambda *_: meals
    assert example("morning", data)["morning"]["nutrition"]["complete_dates"] == []
    from pete_e.application.coach_reports import nutrition

    day = TODAY - DAY
    events = [
        dict(kind="targets", effective="2026-06-10", ranges={"calories_est": [2100, 2400]}),
        dict(kind="targets", effective="2026-06-15", ranges={"calories_est": [3000, 3500]}),
        dict(
            kind="complete",
            date=day.isoformat(),
            complete=True,
            snapshot={"meals_logged": 3},
            recorded=NOW,
        ),
    ]
    meals[-1]["calories_est"] = Decimal("1954.25")
    events[0]["ranges"]["calories_est"][0] = 2100.0
    assert nutrition(meals, day, day, events)["shortfall"] == 145.75
    meals[-1]["meals_logged"] = 2
    assert nutrition(meals, day, day, events)["shortfall"] is None


def test_report_compares_same_work_sets_only():
    from dataclasses import replace

    class Mixed(Source):
        def approved_jefit_history(self, window):
            history = super().approved_jefit_history(window)
            if not history:
                return None
            saved = []
            for w in history.saved:
                first = w.sets[0]
                additional = (
                    replace(
                        first,
                        set_ref="4",
                        weight_kg=Decimal(110),
                        reps=1 if w.session_ref == "3" else 2,
                    ),
                    replace(first, set_ref="5", weight_kg=Decimal(90), set_type="warm-up"),
                    replace(
                        first,
                        set_ref="6",
                        weight_kg=Decimal(80),
                        side="left" if w.session_ref == "3" else "right",
                    ),
                )
                saved.append(replace(w, sets=w.sets + additional))
            return replace(history, saved=tuple(saved))

    progress = example("weekly", Mixed())["weekly"]["progression"]
    assert progress == [
        dict(
            exercise="Squat",
            set_type="work",
            reps=5,
            side=None,
            prior_n=3,
            n=3,
            prior_best_kg=65,
            best_kg=70,
        )
    ]


@pytest.mark.parametrize("sunday", [date(2026, 3, 29), date(2026, 10, 25)])
def test_reschedule_across_clock_and_week_preserves_snapshot(sunday):
    from pete_e.application.coach_approvals import Move, Substitute, Outcome, validate_event
    from pete_e.domain.coach_calendar import Calendar

    data = Source()
    revisions, _ = data.coach_evidence(PROFILE, data.jefit_status(20), NOW)
    r = revisions[0]
    r["effective"] = sunday
    r["routine"]["days"][0]["weekday"] = "Sunday"
    events = []
    monday = sunday + DAY
    first = Calendar(revisions, events, sunday, True).day(sunday)["sessions"][0]
    args = dict(original=sunday, session_id=first["session_id"], revision=1)
    for event in [
        Move(kind="move", to=monday, **args),
        Substitute(kind="substitute", replacement="Bike", **args),
        Outcome(kind="outcome", outcome="completed", performed_on=monday, **args),
    ]:
        events.append(
            validate_event(
                event, monday if isinstance(event, Outcome) else sunday, revisions, events, True
            )
        )
    data.coach_evidence = lambda *_: (revisions, events)
    weekly = example(
        "weekly", data, datetime.combine(monday + 7 * DAY, datetime.min.time(), timezone.utc)
    )["weekly"]
    before = weekly["prior"]["jefit"]
    after = weekly["completed"]["jefit"]
    assert before[0]["status"] == "unknown" and before[-1]["sessions"] == []
    moved = before[-1]["moved_out"][0]
    assert moved == after[0]["sessions"][0]
    assert moved["session_id"] == first["session_id"] and moved["outcome"] == "completed"
    assert moved["scheduled"] == monday.isoformat() and moved["substitution"] == "Bike"
    assert len(moved["changes"]) == 3 and moved["name"] == "Lower"
    # The replacement is unclassified. Only the next Sunday contributes a lift.
    counts = {item["discipline"]: item["planned_slots"] for item in weekly["completed"]["by_discipline"]}
    assert counts["strength"] == 1 and counts["running"] is None


def test_mapping_and_revision_boundaries_and_unknown_history():
    from copy import deepcopy
    from pete_e.application.coach_approvals import Schedule, validate_event
    from pete_e.domain.coach_calendar import Calendar

    data = Source()
    revisions, _ = data.coach_evidence(PROFILE, data.jefit_status(20), NOW)
    r = revisions[0]
    r["effective"] = TODAY
    r["routine"]["days"][0]["weekday"] = 1
    schedule = Schedule(
        kind="schedule",
        effective=TODAY,
        revision=1,
        weeks=2,
        anchor=TODAY,
        offsets={"2": 0, "1": 9},
    )
    assert not Calendar(revisions, [], TODAY, True).day(TODAY + 9 * DAY)["sessions"]
    events = [validate_event(schedule, TODAY, revisions, [], True)]
    cal = Calendar(revisions, events, TODAY, True)
    assert cal.day(TODAY)["status"] == "rest"
    assert cal.day(TODAY - DAY)["revision"] is None
    assert cal.day(TODAY + DAY)["status"] == "unknown"
    slot = cal.day(TODAY + 9 * DAY)["sessions"][0]
    edited = deepcopy(r)
    edited.update(revision=2, effective=TODAY + 7 * DAY)
    edited["routine"]["days"][0]["name"] = "Changed"
    revisions.append(edited)
    assert cal.day(TODAY + 9 * DAY)["sessions"][0]["session_id"] == slot["session_id"]
    edited["routine"]["days"][0]["weekday"] = 2
    assert not cal.day(TODAY + 9 * DAY)["sessions"]
    events.append(
        validate_event(
            schedule.model_copy(update={"revision": 2, "effective": TODAY + 7 * DAY}),
            TODAY,
            revisions,
            events,
            True,
        )
    )
    cal = Calendar(revisions, events, TODAY, True)
    updated = cal.day(TODAY + 9 * DAY)["sessions"][0]
    assert updated["name"] == "Changed" and updated["session_id"] == slot["session_id"]
    assert cal.day(TODAY)["revision"] == 1
    assert Calendar(revisions, events, TODAY, False).day(TODAY)["status"] == "unknown"
    with pytest.raises(ValueError):
        validate_event(schedule, TODAY + DAY, revisions, events, True)


def test_rolling_dates_span_calendar_week():
    data = Source()
    report = example("weekly", data, NOW + 3 * DAY)
    assert report["next_seven"][0]["date"] == "2026-06-18"
    assert report["next_seven"][-1]["date"] == "2026-06-24"
    assert report["weekly"]["upcoming"]["start"] == "2026-06-22"
    assert report["weekly"]["upcoming_jefit"][0]["status"] == "rest"
    assert len(report["weekly"]["longer_trends"]) == 2


def test_approval_rejects_unapproved_drafts_invalid_days_and_unrelated_links():
    from pete_e.application.coach_approvals import Approval, validate_event

    raw = dict(
        request_id=str(UUID(int=5)), approved=True, event={"kind": "priority", "priority": "Race"}
    )
    for invalid in (
        dict(approved=False),
        dict(approved=1),
        dict(profile_id=1),
        dict(event={"kind": "write"}),
    ):
        with pytest.raises(ValueError):
            Approval.model_validate(raw | invalid)
    for event in (
        dict(kind="targets", effective="2026-06-01", ranges={"protein_g": [100, 120]}),
        dict(kind="targets", effective="2026-06-15", ranges={"protein_g": [140, 120]}),
        dict(kind="wear", date="2026-06-16", wear="full"),
        dict(
            kind="move",
            revision=1,
            session_id=str(UUID(int=4)),
            original="2026-06-15",
            to="2026-06-16",
        ),
    ):
        approved = Approval.model_validate(dict(raw, event=event))
        with pytest.raises(ValueError):
            validate_event(approved.event, TODAY, [], [], True)


class RunMorning(Source):
    """A dated JEFIT run, without optional wear, check-in or completion events."""

    def jefit_status(self, profile_id):
        status = super().jefit_status(profile_id)
        status["routine"]["days"][1].update(
            name="Long Run",
            rest=False,
            exercises=[dict(name="Running", exercise_id="running", targets=["1 set"])],
        )
        return status

    def get_recent_running_workouts_for_profile(self, *args, **kwargs):
        return super().get_recent_running_workouts_for_profile(*args, **kwargs)[:3]

    def coach_evidence(self, *args):
        revisions, events = super().coach_evidence(*args)
        return revisions, [e for e in events if e["kind"] == "delivery"]

    def get_health_history_for_profile(self, *args, **kwargs):
        rows = super().get_health_history_for_profile(*args, **kwargs)
        for row in rows:
            row.update(
                hr_resting=50,
                hrv_sdnn_ms=57,
                sleep_asleep_minutes=420,
                sleep_core_minutes=275,
                sleep_awake_minutes=0,
            )
        return rows

    def coach_source_syncs(self, profile_id):
        # 06:45 local, after the 06:30 wake and before the 07:00 deadline.
        return dict(
            super().coach_source_syncs(profile_id),
            metrics=("current", NOW - timedelta(minutes=45), TODAY - self.lag * DAY, 10),
        )


@pytest.mark.parametrize("delivery", ["early", "old", "absent"])
def test_expected_by_is_a_deadline(delivery):
    data = RunMorning()
    if delivery == "old":
        data.lag = 1
    if delivery == "absent":
        feeds = data.coach_source_syncs(20)
        del feeds["metrics"]
        data.coach_source_syncs = lambda *_: feeds
    result = example("morning", data)
    confidence = result["decision_confidence"]
    assert result["sleep_delivery"]["expected_by"] == "2026-06-15T07:00:00+01:00"
    assert confidence["withhold_intensity"]
    assert "strength_coverage_unverified" in confidence["reasons"]
    if delivery == "early":
        assert result["morning"]["pete"]["summary"]["readiness_state"] == "green"
        assert result["sleep_delivery"]["status"] == "observed"
        assert result["morning"]["overnight"]["full_night_confirmed"] is None
        assert confidence["run_guidance"] == "controlled_as_planned"
        assert "apple_health_overdue" not in confidence["reasons"]
    else:
        assert result["sleep_delivery"]["status"] == "delayed"
        assert confidence["run_guidance"] == "hold_for_evidence"


def test_run_caution_and_incomplete_wear():
    data = RunMorning()
    data.get_health_history_for_profile = Source().get_health_history_for_profile
    result = example("morning", data)
    assert result["morning"]["pete"]["summary"]["readiness_state"] == "red"
    assert result["next_seven"][0]["jefit"]["status"] == "scheduled"
    assert result["decision_confidence"]["run_guidance"] == "ease_off"
    for wear in ("partial", "unknown"):
        revisions, events = RunMorning().coach_evidence(PROFILE, data.jefit_status(20), NOW)
        events.append(dict(kind="wear", date=TODAY.isoformat(), wear=wear))
        data.coach_evidence = lambda *_: (revisions, events)
        assert (
            example("morning", data)["decision_confidence"]["run_guidance"] == "hold_for_evidence"
        )


def test_inconsistent_stages_or_old_receipt_cannot_clear_a_run():
    data = RunMorning()

    def broken(*args, **kwargs):
        rows = RunMorning().get_health_history_for_profile(*args, **kwargs)
        rows[0]["sleep_core_minutes"] = 20
        return rows

    data.get_health_history_for_profile = broken
    assert example("morning", data)["decision_confidence"]["run_guidance"] == "hold_for_evidence"
    data = RunMorning()
    feeds = data.coach_source_syncs(20)
    data.coach_source_syncs = lambda *_: dict(
        feeds, metrics=("current", NOW - timedelta(minutes=45), TODAY - DAY, 10)
    )
    assert example("morning", data)["decision_confidence"]["run_guidance"] == "hold_for_evidence"


def test_run_load_caution_even_with_green_readiness():
    data = RunMorning()
    data.get_recent_running_workouts_for_profile = Source().get_recent_running_workouts_for_profile
    result = example("morning", data)
    assert result["morning"]["pete"]["summary"]["readiness_state"] == "green"
    assert result["decision_confidence"]["run_guidance"] == "ease_off"
    assert any("run load" in r for r in result["decision_confidence"]["reasons"])


def test_missing_run_history_and_no_planned_run_are_distinct():
    data = RunMorning()
    data.get_recent_running_workouts_for_profile = lambda *args, **kwargs: []
    decision = example("morning", data)["decision_confidence"]
    assert decision["run_guidance"] == "hold_for_evidence"
    assert "running_history_missing" in decision["reasons"]
    data.jefit_status = Source().jefit_status
    assert example("morning", data)["decision_confidence"]["run_guidance"] == "not_applicable"


def test_fully_evidenced_pete_managed_run_retains_adaptive_suggestion():
    data = RunMorning()
    data.switched = False
    data.coach_evidence = Source().coach_evidence
    result = example("morning", data)
    assert result["decision_confidence"]["status"] == "supported"
    assert result["morning"]["adaptive_suggestion"]


def test_correlated_decimal_sleep_stages_support_effort_only():
    data = RunMorning()

    def decimal_rows(*args, **kwargs):
        rows = RunMorning().get_health_history_for_profile(*args, **kwargs)
        for key, value in rows[0].items():
            if key.endswith("_minutes"):
                rows[0][key] = Decimal(value)
        return rows

    data.get_health_history_for_profile = decimal_rows
    assert (
        example("morning", data)["decision_confidence"]["run_guidance"] == "controlled_as_planned"
    )


@pytest.mark.parametrize("kind", ["morning", "weekly"])
def test_switched_never_consults_pete_plan(kind):
    data = Source()
    data.get_plan_week_reference_for_profile = lambda *_: pytest.fail("legacy plan read")
    report = example(kind, data)
    assert all(not day["items"] for day in report["next_seven"])
    assert report["next_seven"][0]["jefit"]["status"] == "rest"
    assert report["decision_confidence"]["run_guidance"] == "not_applicable"
    assert "unknown_plan" not in report["decision_confidence"]["reasons"]
    if kind == "weekly":
        week = report["weekly"]
        assert not week["upcoming"]["items"]
        for period in ("prior", "completed"):
            assert not week[period]["current_plan_view"]["items"]
    else:
        assert not report["morning"]["fixed_plan"]["items"]


def test_recent_upload_does_not_refresh_old_observations():
    data = RunMorning()
    data.lag = 2
    report = example("morning", data)
    health = report["sources"]["apple_health"]
    assert health["status"] == "current"
    assert health["coverage"] == "stale"
    assert health["observed_date"] == (TODAY - 2 * DAY).isoformat()
    assert report["decision_confidence"]["run_guidance"] == "hold_for_evidence"
    assert "sleep_asleep_minutes=" in report["morning"]["pete"]["coaching_notes"][0]
