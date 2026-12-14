"""Authored data-only captures. No operator payloads, credentials or HTTP."""

from copy import deepcopy
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
import json
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from pete_e.domain.jefit_evidence import observations
from pete_e.domain.jefit_import import bounds, reconcile
from pete_e.domain.jefit_review import SaveReview, reviewed_history
from pete_e.domain.provider_connection import ConnectionUnavailable
from pete_e.domain.workout_evidence import HistoryWindow
from pete_e.infrastructure import jefit_https
from pete_e.infrastructure.jefit_connection import _sessions_request
from pete_e.infrastructure.jefit_reader import SessionsReader
from tests.infrastructure.test_jefit_reader import DAY, Harness, SOURCE, page

pytestmark = pytest.mark.contract
BOUND = replace(SOURCE, connected=True)
WINDOW = HistoryWindow(1, "UTC", DAY, DAY)
CAPTURE = uuid4()
STAMP = 1800000000


def save(client=0, *, offset=0, logs=1, count=2):
    stamp = STAMP - offset * 86400
    return dict(
        id=310 + offset,
        local_id=810 + offset,
        user_id=701,
        date=stamp,
        edit_time=stamp + 100 + [0, 148, 291][client],
        exercise_count=logs,
        unit_system="metric",
        total_weight=[249.9996, 622, 342.499][client],
        workout_time=[44, 45, 60][client],
        rest_time=[3, 120, 120][client],
        calories=[2, 0, 0][client],
        logs=[
            dict(
                local_id=20 + i,
                session_id=310 + offset,
                local_session_id=810 + offset,
                exercise_id=f"d_{999+i}",
                date=stamp,
                record_type="weight_and_reps",
                record=[36.83, 83.59, 37.92][client],
                unit_system="metric",
                log_sets=[
                    dict(
                        local_id=(600 if client else 500) + j,
                        exercise_log_id=20 + i,
                        index=j,
                        date=stamp + j,
                        type="warm-up",
                        interval=None,
                        weight=(66.1386787 if client == 2 else 66.1386786)
                        if j == 0
                        else 71.6502352,
                        reps=([4, 4, 6] if j == 0 else [4, 5, 5])[client],
                    )
                    for j in range(count)
                ],
            )
            for i in range(logs)
        ],
    )


def data(*rows, **extra):
    reply = page()
    reply.content = json.dumps(dict(data=rows, **extra)).encode()
    return reply


def harness(*responses):
    h = Harness(*responses)
    h.reader = SessionsReader(transport=h.send, attest=h.attest, budget=h.budget)
    return h


def read(h, start, end, zone="UTC"):
    return h.reader.read_under_lease(
        replace(BOUND, timezone_name=zone),
        SimpleNamespace(read=lambda _: {"pat": "first"}),
        dict(start=start.isoformat(), end=end.isoformat()),
        *bounds(start, end, zone),
    )


def approval(binding=BOUND, window=WINDOW, capture=CAPTURE, pairs=((310, 810),)):
    return SaveReview(
        window,
        binding.id,
        binding.account_id,
        capture,
        frozenset(pairs),
        operator_approved=True,
        identity_and_scope_verified=True,
        current_trees_verified=True,
        fresh_complete_window_verified=True,
        individual_pounds_verified=True,
    )


def select(*rows, proof=approval(), issues=()):
    return reviewed_history(
        BOUND,
        proof.window,
        proof,
        CAPTURE,
        "partial",
        {"data_only_unverified", *issues},
        observations(list(rows), "701"),
    )


def test_week_overlap_rest_days_single_day_anomaly_and_explicit_save():
    week = [
        save(offset=i, logs=n, count=4)
        for i, n in zip([0, 2, 4, 6], [6, 6, 6, 5], strict=True)
    ]
    last = week[-1]["logs"][-1]["log_sets"]
    last.append(dict(last[-1], index=4, local_id=504))
    # Three four-set logs and two more reps-only sets on a fourth log.
    rest = week[-1]["logs"]
    rest[3]["log_sets"] = rest[3]["log_sets"][:2]
    last.extend(dict(last[-1], index=j, local_id=500 + j) for j in (5, 6))
    for log in rest[:4]:
        log["record_type"] = "reps"
        for item in log["log_sets"]:
            del item["weight"]
    h = harness(data(), data(), data(week[0]), data(*week), data())
    for _ in range(2):
        assert h.read() == ([], "empty", None)
    two = read(h, DAY - timedelta(days=1), DAY)
    seven = read(h, DAY - timedelta(days=6), DAY)
    assert two[0] == seven[0][:1] and two[1] == seven[1] == "partial"
    logs = [log for row in seven[0] for log in row["logs"]]
    assert len(logs) == 23 and sum(len(log["log_sets"]) for log in logs) == 93
    assert sum("weight" in s for log in logs for s in log["log_sets"]) == 79
    assert h.read() == ([], "empty", None)
    assert h.calls[2].endswith("?startDate=1799884800&endDate=1800057600")


@pytest.mark.parametrize(
    "day,hours", [(date(2026, 3, 29), 23), (date(2026, 10, 25), 25)]
)
def test_wire_dst(day, hours):
    h = harness(data())
    assert read(h, day, day, "Europe/London")[1] == "empty"
    start = int(bounds(day, day, "Europe/London")[0])
    assert h.calls[0].endswith(f"?startDate={start}&endDate={start+hours*3600}")


@pytest.mark.parametrize(
    "bad",
    [
        page(save()),
        data(save(), next="x"),
        data(save(), dict(save(offset=1), user_id=702)),
        data(save(), dict(save(), local_id=1)),
        data(dict(save(), date=1)),
        page(status=302),
    ],
)
def test_rejection(bad):
    assert harness(bad).read()[1] == "unavailable"


def test_nested_conflicts_and_access():
    for key, value in [
        ("date", 1),
        ("exercise_log_id", 777),
        ("index", 1),
        ("reps", 1.2),
    ]:
        row = save()
        row["logs"][0]["log_sets"][0][key] = value
        assert not harness(data(row)).read()[0]
    h = harness(
        page(status=429, headers={"Retry-After": "9"}), page(status=503), data()
    )
    assert h.read()[1] == "unavailable" and h.waits == [9] and len(h.calls) == 2
    h = harness(data())
    h.reader.attest = lambda pat: ("701", "write")
    assert h.read()[2] == "access" and not h.calls


def test_fixed_https_stream_guard(monkeypatch):
    factory = MagicMock()
    monkeypatch.setattr(jefit_https, "HTTPSConnection", factory)
    request = _sessions_request(
        BOUND,
        {"pat": "first"},
        lambda _: ("701", "read-only"),
        {"startDate": 10, "endDate": 20},
    )
    with pytest.raises(ConnectionUnavailable, match="quota"):
        jefit_https.protected_get(request)
    monkeypatch.setattr(jefit_https, "_require_trial_authority", lambda: None)
    for field, value in [
        ("method", "POST"),
        ("url", "https://other.invalid/"),
        ("url", request.url + "&page=2"),
    ]:
        bad = deepcopy(request)
        setattr(bad, field, value)
        with pytest.raises(ConnectionUnavailable):
            jefit_https.protected_get(bad)
    factory.assert_not_called()
    response = factory.return_value.getresponse.return_value.__enter__.return_value
    response.getheaders.return_value = [("Content-Type", "application/json")]
    response.status = 200
    response.read1.side_effect = [b'{"data":[]}', b""]
    assert jefit_https.protected_get(request).content == b'{"data":[]}'
    factory.assert_called_once_with("www.jefit.com", timeout=5)
    response.read1.side_effect = [b"x" * 16384] * 65
    with pytest.raises(ConnectionUnavailable):
        jefit_https.protected_get(request)
    assert factory.return_value.close.call_count == 2


@pytest.mark.parametrize(
    "gate",
    [
        "operator_approved",
        "identity_and_scope_verified",
        "current_trees_verified",
        "fresh_complete_window_verified",
        "individual_pounds_verified",
    ],
)
def test_independent_gates(gate):
    assert not select(save(), proof=replace(approval(), **{gate: False})).evidence


def test_shortened_saved_is_not_a_partial_revision_of_another_date():
    window = replace(WINDOW, start=DAY - timedelta(days=1))
    proof = approval(window=window, pairs=((310, 810), (311, 811)))
    history = select(
        save(offset=1, logs=6, count=4), save(logs=2, count=6), proof=proof
    )
    assert [len(w.sets) for w in history.evidence.completed] == [24, 12]
    assert history.describe()["workout_count"] == 2
    for wrong in [
        dict(connection_id=uuid4()),
        dict(account_id="702"),
        dict(capture=uuid4()),
        dict(saved_pairs=frozenset()),
    ]:
        assert not select(save(), proof=replace(approval(), **wrong)).evidence


def test_metric_set_units_and_missing_unknown_zero():
    row = save(count=4)
    log = row["logs"][0]
    for item, lb, kind in zip(
        log["log_sets"],
        [38.5808, 13.2277, 44.0924, 22.0462],
        ["warm-up", "drop", "failure", "other"],
        strict=True,
    ):
        item.update(weight=lb, type=kind)
    rows, _, _ = harness(data(row)).read()
    items = select(*rows).evidence.completed[0].sets
    assert [s.set_type for s in items] == ["warm-up", "drop", "failure", "other"]
    assert [round(s.weight_kg, 1) for s in items] == [17.5, 6, 20, 10]
    assert items[0].weight_kg == Decimal("38.5808") * Decimal("0.45359237")
    for item in log["log_sets"]:
        item["weight"] = 0
    assert Decimal(select(row).report()["volume_kg_reps"]) == 0
    del item["weight"]
    assert select(row).report()["volume_kg_reps"] is None
    log.update(record_type="reps")
    for item in log["log_sets"]:
        item.pop("weight", None)
    assert select(row).evidence.completed[0].sets[0].weight_kg is None
    log["record_type"] = "duration"
    assert not select(row).evidence


def test_reordered_tied_regressed_moved_and_missing_children():
    def compare(row):
        return reconcile([(save(),)], [row], *bounds(DAY, DAY, "UTC"))

    ordered = save()
    ordered["logs"][0]["log_sets"].reverse()
    assert "revision_uncertain" not in compare(ordered)
    for patch, code in [
        (dict(edit_time=STAMP + 100), "edit_tie"),
        (dict(edit_time=STAMP), "edit_regression"),
        (dict(date=STAMP + 1), "possible_move"),
        (dict(local_id=811), "identity_conflict"),
        (dict(logs=[]), "missing_log"),
    ]:
        issues = compare(dict(save(1), **patch))
        assert code in issues and not select(save(1), issues=issues).evidence
    partial = save(1)
    partial["logs"][0]["log_sets"].pop()
    assert "missing_set" in compare(partial)
    partial = save(1)
    partial["logs"][0]["exercise_id"] = "d_1"
    assert "tree_conflict" in compare(partial)


def test_snapshot_preserves_only_reviewed_observations():
    from tests.application import test_profile_workouts as scoped

    context = scoped.LegacyPlanGenerationContextAssembler(
        data_source=scoped.ReadOnlyDataSource(),
        settings_source=scoped._settings(),
        profile_source=scoped.PersistedProfileSource(),
    ).assemble(generation_date=scoped.GENERATION_DATE)
    window = scoped.WINDOW
    binding = replace(
        BOUND, profile_id=window.profile_id, timezone_name=window.timezone
    )
    row = save(2)
    stamp = int(bounds(window.start, window.cutoff, window.timezone)[0]) + 3600
    row.update(date=stamp, edit_time=stamp + 250)
    row["logs"][0]["date"] = stamp
    for item in row["logs"][0]["log_sets"]:
        item["date"] = stamp
    current = reviewed_history(
        binding,
        window,
        approval(binding, window),
        CAPTURE,
        "partial",
        {"data_only_unverified", "revision_uncertain"},
        observations([row], "701"),
    )
    snapshot = replace(context, observed_history=current)
    assert snapshot.diagnostics()["version"] == 2
    assert snapshot.diagnostics()["sources"]["completed_history"]["workout_count"] == 1
    assert snapshot.training_maxes == context.training_maxes
    assert scoped.project(snapshot).weekly_load == scoped.project(context).weekly_load
    assert snapshot.snapshot_id != context.snapshot_id


def test_cache_or_unexpected_pagination_blocks_selection():
    reply = data(save())
    reply.headers["Age"] = "60"
    assert harness(reply).read()[1:] == ("stale", "cache")
    for header in ("Link", "X-Page", "X-Pagination", "Content-Range", "Next-Cursor"):
        reply = data(save())
        reply.headers[header] = "1"
        assert harness(reply).read()[1] == "unavailable"
    reply = data(save())
    reply.content = reply.content.replace(b"66.1386786", b"1e999999")
    assert harness(reply).read()[1] == "unavailable"
    for reason in ("cache", "missing_session", "missing_set", "truncated"):
        assert select(save(), issues={reason}).report()["workout_count"] is None
