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
            "2027-01-01",
            "2027-03-30",
            "2",
            str(CAPTURE),
            "89",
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
    assert api.authorize_reads.call_args.args[1].overlap_days == 14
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
    api.daily.assert_called_once_with(1, CAPTURE)
    assert "retained" in capsys.readouterr().out
    result.omissions.append("missing_session")
    with pytest.raises(SystemExit, match="private review"):
        jefit_daily.main()
    result.coverage = "unavailable"
    with pytest.raises(SystemExit, match="unavailable"):
        jefit_daily.main()
