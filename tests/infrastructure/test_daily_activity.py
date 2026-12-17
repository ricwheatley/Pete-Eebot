"""Local saved policy never asserts provider completeness."""

from dataclasses import replace
from datetime import timedelta

import pytest

from pete_e.domain.jefit_evidence import observations
from pete_e.domain.jefit_review import daily_history, private_summary
from pete_e.domain.workout_evidence import SavedActivity
from tests.infrastructure.test_jefit_verification import BOUND, CAPTURE, WINDOW, save

pytestmark = pytest.mark.contract


def projection(row, *issues, window=WINDOW):
    return daily_history(
        BOUND,
        window,
        dict(
            target_id=CAPTURE,
            session_count=1,
            start_date=WINDOW.start,
            end_date=WINDOW.cutoff,
            coverage="partial",
            omissions=["data_only_unverified", *issues],
        ),
        observations([row], BOUND.account_id),
    )


def test_short_saved_observation_and_summary():
    row = save(count=1)
    history = projection(row)
    assert (
        isinstance(history, SavedActivity) and history.evidence is history.proof is None
    )
    assert history.report()["rep_count"] == 4
    assert history.report()["volume_kg_reps"] is None
    text = private_summary(row, [], WINDOW.timezone)
    assert "4 reps × 30.00 kg" in text and "701" not in text
    assert "Withheld" in private_summary(row, ["missing_metric"], WINDOW.timezone)
    assert not isinstance(
        projection(row, window=replace(WINDOW, profile_id=2)), SavedActivity
    )
    assert not isinstance(
        projection(
            row,
            window=replace(
                WINDOW,
                cutoff=WINDOW.cutoff + timedelta(days=1),
                start=WINDOW.start + timedelta(days=1),
            ),
        ),
        SavedActivity,
    )
    row["logs"][0]["record_type"] = "reps"
    del row["logs"][0]["log_sets"][0]["weight"]
    assert "kg" not in projection(row).report()["summary"]


@pytest.mark.parametrize(
    "issue",
    [
        "missing_session",
        "edit_tie",
        "edit_regression",
        "possible_move",
        "missing_set",
        "identity_conflict",
        "missing_log",
        "tree_conflict",
    ],
)
def test_conflicts_are_not_saved(issue):
    assert projection(save(), issue).report()["workout_count"] is None


def test_missing_or_conflicting_units():
    row = save()
    row["logs"][0]["log_sets"][0]["weight"] = None
    assert projection(row).report()["set_count"] is None
    assert (
        projection(dict(save(), unit_system="imperial")).report()["set_count"] is None
    )


def test_daily_consent_is_distinct(monkeypatch):
    from unittest.mock import Mock
    from pete_e.cli import jefit_operations

    api = Mock()
    answers = iter(
        [
            "1",
            str(CAPTURE),
            "Europe/London",
            "2",
            str(CAPTURE),
            "129600",
            "14",
            "SAVED ACTIVITY AND INDIVIDUAL POUNDS",
            "2027-04-01T00:00:00+01:00",
            "EXTERNAL READERS COORDINATED",
            "AUTHORIZE DAILY READS",
        ]
    )
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    jefit_operations.run("authorize-daily", api, Mock())
    decision = api.authorize_reads.call_args.args[1]
    assert decision.overlap_days == 14
    assert decision.first is decision.last is decision.cap is None
    api.capture.assert_not_called()


def test_standalone_timer(monkeypatch, capsys):
    from types import SimpleNamespace
    from unittest.mock import Mock

    resource = pytest.importorskip("resource")
    from pete_e.cli import jefit_daily
    from pete_e.infrastructure import postgres_dal, schema_migrations, jefit_operations

    monkeypatch.setattr(resource, "setrlimit", Mock())
    monkeypatch.setattr(jefit_daily.logging, "disable", Mock())
    monkeypatch.setattr(jefit_daily.os, "geteuid", lambda: 1001)
    monkeypatch.setattr(jefit_daily.sys, "argv", ["daily", "1", str(CAPTURE)])
    monkeypatch.setattr(postgres_dal, "get_pool", Mock())
    monkeypatch.setattr(postgres_dal, "get_database_url", lambda: "synthetic")
    monkeypatch.setattr(
        schema_migrations,
        "inspect_database",
        lambda _: SimpleNamespace(compatible=True),
    )
    api = Mock()
    monkeypatch.setattr(jefit_operations, "JefitOperations", lambda _: api)
    result = SimpleNamespace(
        revision=CAPTURE, coverage="partial", omissions=["data_only_unverified"]
    )
    api.daily.return_value = result
    jefit_daily.main()
    api.daily.assert_called_once_with(1, CAPTURE, backfill=False)
    assert "retained" in capsys.readouterr().out
    result.omissions.append("missing_session")
    with pytest.raises(SystemExit, match="private review"):
        jefit_daily.main()
    result.coverage = "unavailable"
    with pytest.raises(SystemExit, match="unavailable"):
        jefit_daily.main()


def test_duration_sets_preserve_weighted_work_in_same_session():
    from copy import deepcopy

    row = save(count=1)
    plank = deepcopy(row["logs"][0])
    plank.update(record_type="duration", local_id=381, exercise_id="d_55")
    item = plank["log_sets"][0]
    for field in ("reps", "weight", "interval"):
        item.pop(field, None)
    item.update(duration=60, exercise_log_id=381)
    row["logs"].append(plank)
    row.update(exercise_count=2, total_time=180)
    history = projection(row)
    assert history.saved[0].sets[-1].duration_seconds == 60
    assert history.report()["duration_seconds"] == 180
    assert history.report()["rep_count"] == 4
    assert "60 s" in history.report()["summary"]


def test_routine_order_owner_and_applicable_fields():
    from pete_e.domain.jefit_routine import routine_view

    row = dict(
        id="u_1",
        exercise_id=1,
        is_system_exercise=True,
        exercise={"name": "Plank", "id": "d_000000000001"},
        applicable_set_fields=["duration"],
        sets=[dict(duration=60, reps=99, weight_lbs=33, rest_time=0)],
    )
    body = dict(
        data=dict(
            id="u_2",
            name="Plan",
            days=[
                dict(
                    index=2,
                    id="u_3",
                    user_id=7,
                    name="Rest",
                    rest_day=True,
                    day_exercises=[],
                ),
                dict(index=1, id="u_4", user_id=7, name="Core", day_exercises=[row]),
            ],
        )
    )
    assert routine_view(body, "7")["days"][0]["exercises"][0]["targets"] == [
        "60 s · 0 s rest"
    ]
    with pytest.raises(ValueError):
        routine_view(body, "9")
    assert routine_view({"data": None}, "7") == {}
    row["exercise_id"] = 2
    with pytest.raises(ValueError, match="identity mismatch"):
        routine_view(body, "7")


def test_expanded_exercise_must_match_log_reference():
    row = save(count=1)
    log = row["logs"][0]
    log["exercise"] = {"id": log["exercise_id"], "name": "Display only"}
    assert isinstance(projection(row), SavedActivity)
    log["exercise"]["id"] = "d_999999"
    assert not isinstance(projection(row), SavedActivity)


def test_routine_message_uses_only_current_prescriptions():
    from types import SimpleNamespace
    from pete_e.application.weekly_plan_message import RoutineMessageBuilder

    from datetime import date, datetime, timezone
    from pete_e.domain.workout_switch import WorkoutSwitch

    monday = date(2026, 10, 5)
    status = {}
    routine = dict(id=1, name="Strength", days=[
        dict(id=2, name="Push", exercises=[dict(name="Press", targets=["5 reps", "6 reps"])]),
        dict(id=3, name="Rest", rest=True, weekday="Tuesday", exercises=[]),
    ])
    source = SimpleNamespace(
        get_workout_switch=lambda _: WorkoutSwitch(1, datetime(2026, 1, 1, tzinfo=timezone.utc), "UTC"),
        jefit_status=lambda _: status,
        coach_evidence=lambda *_: ([dict(grant_id=1, revision=1, effective=monday, routine=routine)], []),
    )
    builder = RoutineMessageBuilder(source, 1)
    assert "unavailable" in builder.build_message()
    status.update(routine_state="stale", routine=routine)
    assert "unavailable" in builder.build_message()
    status.update(routine_state="current")
    message = builder.build_message(target_date=monday)
    assert "Push" not in message
    assert "Tue 06 Oct · Rest" in message and message.count("Schedule unknown") == 6
    routine["days"][0]["weekday"] = "Monday"
    message = builder.build_message(target_date=monday)
    assert "Mon 05 Oct · Push" in message
    assert "Press · 2 sets" in message


def test_saved_plan_labels_resolve_system_ids_without_changing_the_import():
    from pete_e.infrastructure.jefit_dashboard import label_routine, _library

    assert all(key.startswith("d_") for key in _library())
    key = "d_000000000453"
    sparse = dict(name=key, exercise_id=key, muscle="other/misc", targets=["5 reps"])
    plan = {"days": [{"exercises": [
        sparse,
        dict(sparse, name=453),
        dict(sparse, name="Owner label", muscle="back", kind="duration"),
        dict(sparse, name="u_000000000453", exercise_id="u_000000000453"),
        dict(sparse, name="d_999999999999", exercise_id="d_999999999999"),
    ]}]}
    rows = label_routine(plan)["days"][0]["exercises"]
    assert len(rows) == 5
    assert rows[0] == rows[1]
    assert rows[0]["name"] == "Barbell Military Press"
    assert rows[0]["muscle"] == "shoulders"
    assert rows[0]["kind"] == "weight_and_reps"
    assert rows[0]["targets"] == ["5 reps"]
    assert rows[2]["name"] == "Owner label"
    assert rows[2]["muscle"] == "back" and rows[2]["kind"] == "duration"
    assert rows[3]["name"] is rows[4]["name"] is None
    assert sparse["name"] == key
