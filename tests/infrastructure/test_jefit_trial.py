"""Synthetic trial terms and strict one-shot validation."""

from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

import pytest

from pete_e.domain.jefit_import import bounds
from pete_e.infrastructure.jefit_trial import TrialGrant, validated_rows
from pete_e.infrastructure.jefit_trial_ledger import delay_seconds
from tests.infrastructure.test_jefit_verification import data, save, DAY

pytestmark = pytest.mark.contract


def terms():
    return TrialGrant(
        uuid4(),
        uuid4(),
        1,
        "Europe/London",
        date(2025, 3, 30),
        datetime.now(timezone.utc) + timedelta(minutes=3),
        3,
        uuid4(),
    )


def test_fixed_adjacent_windows_and_limits():
    grant = terms()
    assert grant.parameters()["cap"] == 3
    ranges = [bounds(a, b, grant.zone) for a, b in grant.windows()]
    assert [b - a for a, b in ranges] == [23 * 3600, 86400, 47 * 3600]
    assert ranges[0][1] == ranges[1][0]
    for changes in [
        dict(per_minute=True),
        dict(per_minute=0),
        dict(profile_id=None),
        dict(expires=datetime(2026, 1, 1)),
        dict(first=date(2011, 12, 29), zone="Pacific/Apia"),
    ]:
        with pytest.raises(ValueError):
            replace(grant, **changes).parameters()


def test_invalid_delay_blocks_indefinitely():
    for bad in (None, "", "-1", "1.2", "1" * 10, " tomorrow", 2):
        assert delay_seconds(bad) is None
    assert delay_seconds("9999") == 9999


def test_untrusted_window():
    lower, upper = bounds(DAY, DAY, "UTC")
    assert validated_rows(data(save()), "701", lower, upper)
    malformed = data(save())
    malformed.content = b'{"data":[], "data":[]}'
    for response in (
        data(),
        malformed,
        data(save(), page=1),
        data(dict(save(), user_id=702)),
        data(dict(save(), date=upper)),
        data(dict(save(), unit_system="imperial")),
        data(save(), save()),
        data(dict(save(), logs=[])),
    ):
        with pytest.raises(ValueError):
            validated_rows(response, "701", lower, upper)
    for key in ["Age", "X-Page", "Link"]:
        response = data(save())
        response.headers[key] = "1"
        with pytest.raises(ValueError):
            validated_rows(response, "701", lower, upper)


def test_repeated_owner_is_checked_without_changing_audit_facts():
    from pete_e.domain.jefit_evidence import observations

    row = save(logs=2)
    baseline = observations([row], "701")
    for log in row["logs"]:
        log["user_id"] = row["user_id"]
        for item in log["log_sets"]:
            item["user_id"] = row["user_id"]
    result = validated_rows(data(row), "701", *bounds(DAY, DAY, "UTC"))
    assert (
        result[row["id"], row["local_id"]]["logs"][1]["log_sets"][1]["user_id"] == 701
    )
    assert observations([row], "701") == baseline


@pytest.mark.parametrize("level", ["log", "set", "set_without_log_owner"])
@pytest.mark.parametrize("bad", [702, None, True, 701.0, "701", 0])
def test_reject_bad_nested_owner_anywhere(level, bad):
    row = save(logs=2)
    log = row["logs"][-1]
    if level != "set_without_log_owner":
        log["user_id"] = 701
    item = log["log_sets"][-1]
    item["user_id"] = 701
    child = log if level == "log" else item
    child["user_id"] = bad
    with pytest.raises(ValueError, match="Invalid child owner"):
        validated_rows(data(row), "701", *bounds(DAY, DAY, "UTC"))


def test_matching_owner_cannot_override_parent_or_index_checks():
    row = save()
    log = row["logs"][0]
    log["user_id"] = 701
    item = log["log_sets"][-1]
    item.update(user_id=701, exercise_log_id=999)
    with pytest.raises(ValueError):
        validated_rows(data(row), "701", *bounds(DAY, DAY, "UTC"))
    item.update(exercise_log_id=log["local_id"], index=log["log_sets"][0]["index"])
    with pytest.raises(ValueError):
        validated_rows(data(row), "701", *bounds(DAY, DAY, "UTC"))
