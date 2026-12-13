"""J01 v1. Synthetic policy examples only. No HTTP, application or database port."""

import json
from copy import deepcopy
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

import pytest

pytestmark = pytest.mark.contract
ROOT = Path(__file__).parents[1] / "fixtures" / "jefit"
API = "https://www.jefit.com/api/v2"
SOURCE = ("profile-a", "connection-a", "jefit", 701)


def read(name):
    return json.loads((ROOT / name).read_text(), parse_float=Decimal)["data"]


@pytest.fixture
def session():
    return read("sessions.json")[0]


def test_distinct_filter_contracts():
    # Symbolic bounds only. No approved encoding for session filters.
    contract = (ROOT.parents[2] / "docs/jefit_rest_contract_v1.md").read_text()
    (sessions,) = [
        line.removeprefix("GET ")
        for line in contract.splitlines()
        if line.startswith("GET ")
    ]
    assert sessions == f"{API}/user/sessions?startDate=…&endDate=…"
    history = f"{API}/user/exercises/u_70123/logs?start_date=100&end_date=103"

    def filters(url):
        return parse_qs(urlsplit(url).query)

    assert filters(sessions) == {"startDate": ["…"], "endDate": ["…"]}
    bounds = filters(history)
    assert [
        t
        for t in range(100, 104)
        if int(bounds["start_date"][0]) < t < int(bounds["end_date"][0])
    ] == [101, 102]


@pytest.mark.parametrize(
    "day,hours", [(date(2026, 3, 29), 23), (date(2026, 10, 25), 25)]
)
def test_source_day_uses_successive_midnights(day, hours):
    zone = ZoneInfo("Europe/London")
    start, end = [
        datetime.combine(d, time.min, zone).timestamp()
        for d in (day, day + timedelta(days=1))
    ]
    assert end - start == hours * 3600
    assert [
        datetime.fromtimestamp(t, zone).date() == day
        for t in (start - 1, start, end - 1, end)
    ] == [False, True, True, False]


def inspect_page(body, owner=701):
    """Structural triage only. Even a plausible page cannot certify coverage."""
    if not isinstance(body, dict) or not isinstance(body.get("data"), list):
        return "malformed"
    rows = body["data"]
    if any(not isinstance(row, dict) for row in rows):
        return "malformed"
    if any(
        type(row.get("user_id")) is not int or row["user_id"] != owner for row in rows
    ):
        return "identity conflict"
    if body.keys() != {"data"}:
        return "unknown envelope"
    if not rows:
        return "empty observation"
    for row in rows:
        if any(
            type(row.get(key)) is not int
            for key in ("id", "local_id", "date", "edit_time")
        ):
            return "incomplete"
        logs = row.get("logs")
        if (
            not isinstance(logs, list)
            or not logs
            or len(logs) != row.get("exercise_count")
        ):
            return "incomplete"
        for log in logs:
            if (
                not isinstance(log, dict)
                or type(log.get("local_id")) is not int
                or not {"record_type", "exercise_id", "date"} <= log.keys()
                or not isinstance(log.get("log_sets"), list)
                or not log["log_sets"]
            ):
                return "incomplete"
            if (log.get("session_id"), log.get("local_session_id")) != (
                row.get("id"),
                row.get("local_id"),
            ):
                return "parent conflict"
            for item in log["log_sets"]:
                if (
                    not isinstance(item, dict)
                    or type(item.get("local_id")) is not int
                    or not BASE <= item.keys()
                ):
                    return "incomplete"
                # Hypothesis only. The guide doesn't establish this namespace.
                if item["exercise_log_id"] != log.get("local_id"):
                    return "parent conflict"
    return "unverified"


@pytest.mark.parametrize(
    "body", [None, [], {}, {"data": None}, {"data": {}}, {"data": [None]}]
)
def test_malformed_is_never_empty(body):
    assert inspect_page(body) == "malformed"


@pytest.mark.parametrize("value", [None, {}, [], [None]])
@pytest.mark.parametrize("nested", [True, False])
def test_incomplete_children(session, value, nested):
    parent, key = (session["logs"][0], "log_sets") if nested else (session, "logs")
    del parent[key]
    assert inspect_page({"data": [session]}) == "incomplete"
    parent[key] = value
    assert inspect_page({"data": [session]}) == "incomplete"


@pytest.mark.parametrize("field", ["id", "local_id", "edit_time", "date"])
def test_missing_session_reference(session, field):
    del session[field]
    assert inspect_page({"data": [session]}) == "incomplete"


def test_empty_truncated_and_mixed_owners(session):
    assert inspect_page({"data": []}) == "empty observation"
    assert inspect_page({"data": [session]}) == "unverified"
    for metadata in ({"next": "opaque"}, {"total_count": 2}, {"has_more": True}):
        assert inspect_page({"data": [session], **metadata}) == "unknown envelope"
    for other in (None, 702, "701", True):
        assert (
            inspect_page({"data": [session, dict(session, user_id=other)]})
            == "identity conflict"
        )
    del session["user_id"]
    assert inspect_page({"data": [session]}) == "identity conflict"


@pytest.mark.parametrize("field", ["session_id", "local_session_id", "exercise_log_id"])
def test_parent_conflict(session, field):
    log = session["logs"][0]
    parent = log["log_sets"][0] if field == "exercise_log_id" else log
    parent[field] += 1
    assert inspect_page({"data": [session]}) == "parent conflict"


def resolve(local, catalog):
    matches = [row["id"] for row in catalog if row["local_id"] == local]
    return matches[0] if len(matches) == 1 else None


def test_custom_detail_requires_catalog(session):
    library, custom = session["logs"][:2]
    detail = read("detail.json")
    catalog = read("catalog.json")
    assert (library["exercise_id"], custom["exercise_id"]) == ("d_70123", "u_70123")
    assert detail["local_id"] == custom["local_id"]
    assert detail["exercise_id"] == "u_9"
    assert resolve(detail["exercise_id"], catalog) == custom["exercise_id"]
    assert resolve("u_9", catalog[:1]) is None
    assert resolve("u_9", catalog + [{"local_id": "u_9", "id": "u_99"}]) is None
    assert resolve("u_000009", catalog) is None
    assert resolve(9, catalog) is None


def eligible(raw, *, verified_finished_revision=None, coverage=False, stale=False):
    # Evidence supplied independently of any apparent wire flag.
    return (
        coverage
        and not stale
        and "status" not in raw
        and inspect_page({"data": [raw]}) == "unverified"
        and verified_finished_revision == raw
    )


def test_no_completion_inference(session):
    assert "completed" not in session
    for candidate in (
        session,
        dict(session, logs=[]),
        dict(session, status="in_progress"),
        dict(session, completed=True),
        dict(session, total_time=0),
    ):
        assert not eligible(candidate, coverage=True)
    proof = deepcopy(session)
    assert not eligible(session, verified_finished_revision=proof)
    assert eligible(session, verified_finished_revision=proof, coverage=True)
    assert not eligible(
        session, verified_finished_revision=proof, coverage=True, stale=True
    )
    active = dict(session, status="in_progress")
    assert not eligible(active, verified_finished_revision=active, coverage=True)
    session["logs"][0]["log_sets"][1]["reps"] += 1
    assert not eligible(session, verified_finished_revision=proof, coverage=True)


FIELDS = {
    "weight_and_reps": {"weight", "reps", "interval"},
    "reps": {"reps", "interval"},
    "duration": {"duration"},
    "reps_and_duration": {"reps", "duration"},
    "cardio": {"duration", "calories", "distance", "speed", "laps"},
}
BASE = {"local_id", "exercise_log_id", "index", "type", "date"}


def candidate(kind, item):
    if kind not in FIELDS or item["type"] not in {
        "warm-up",
        "default",
        "drop",
        "failure",
    }:
        return "unsupported"
    metrics = item.keys() - BASE
    if metrics - FIELDS[kind]:
        return "unexpected"
    required = FIELDS[kind] - {"interval", "calories", "speed", "laps"}
    if not required <= metrics:
        return "missing"
    values = {key: item[key] for key in metrics}
    for key, value in values.items():
        if key == "interval" and value is None:
            continue
        if type(value) not in (int, Decimal) or value < 0:
            return "invalid"
    if "weight" in values:
        values["kg"] = values["weight"] * Decimal("0.45359237")
    return values


def test_mixed_session_raw_fields_and_conversion(session):
    assert session["unit_system"] == "metric"
    logs = {log["record_type"]: log["log_sets"] for log in session["logs"]}
    assert logs.keys() == FIELDS.keys()
    lifted = logs["weight_and_reps"]
    assert [item["type"] for item in lifted] == [
        "warm-up",
        "default",
        "drop",
        "failure",
    ]
    warm, work, drop, failure = [candidate("weight_and_reps", item) for item in lifted]
    assert warm["kg"] == 0 and warm["interval"] is None
    assert work == {
        "kg": Decimal("45.586033185"),
        "weight": Decimal("100.5"),
        "reps": 6,
        "interval": 90,
    }
    assert drop["interval"] == 0
    assert "interval" not in failure and failure["reps"] == 0
    assert candidate("reps", logs["reps"][0]) == {"reps": 8, "interval": 30}
    assert candidate("duration", logs["duration"][0]) == {"duration": 60}
    assert candidate("reps_and_duration", logs["reps_and_duration"][0]) == {
        "reps": 5,
        "duration": 40,
    }
    assert candidate("cardio", logs["cardio"][0]) == {
        "duration": 500,
        "calories": 50,
        "distance": Decimal("1.5"),
        "speed": 10,
        "laps": 3,
    }


def test_unsupported_and_missing_are_not_zero(session):
    item = session["logs"][0]["log_sets"][0]
    assert candidate("unknown", item) == "unsupported"
    assert candidate("weight_and_reps", dict(item, type="unknown")) == "unsupported"
    assert candidate("duration", dict(item, duration=60)) == "unexpected"
    for weight in (None, "10", True, -1):
        assert candidate("weight_and_reps", dict(item, weight=weight)) == "invalid"
    del item["weight"]
    assert candidate("weight_and_reps", item) == "missing"
    assert candidate("weight_and_reps", dict(item, weight_lbs=50)) == "unexpected"


def observations(rows, source=SOURCE):
    result = {}
    for row in rows:
        key = source + ("session", row["id"], row["local_id"])
        for log in row["logs"]:
            for item in log["log_sets"]:
                identity = key + ("log", log["local_id"], "set", item["local_id"])
                revision = (
                    row["date"],
                    row["edit_time"],
                    log["exercise_id"],
                    log["record_type"],
                    item,
                )
                if result.setdefault(identity, revision) != revision:
                    raise ValueError("conflicting duplicate")
    return result


def test_scoped_keys_and_order(session):
    baseline = observations([session])
    assert len(baseline) == 8
    other = dict(session, user_id=702)
    assert baseline.keys().isdisjoint(
        observations([other], ("profile-b", "connection-b", "jefit", 702))
    )
    assert observations([session, session]) == baseline
    session["logs"].reverse()
    session["logs"][-1]["log_sets"].reverse()
    assert observations([session]) == baseline


def test_correction_move_replacement_and_late_replay(session):
    original = observations([session])
    corrected = deepcopy(session)
    corrected["logs"][0]["log_sets"][1]["reps"] = 7
    with pytest.raises(ValueError, match="conflicting duplicate"):
        observations([session, corrected])
    corrected["edit_time"] += 60
    moved = dict(corrected, date=session["date"] + 86400)
    replacement = dict(
        moved, id=902, logs=[dict(log, session_id=902) for log in moved["logs"]]
    )
    assert original.keys().isdisjoint(observations([replacement]))
    # Append-only receipts. No ranking by edit_time or by last arrival.
    receipts = {}
    for command, row in [
        ("first", session),
        ("edit", corrected),
        ("move", moved),
        ("first", session),
    ]:
        if command not in receipts:
            receipts[command] = observations([row])
        else:
            assert receipts[command] == original
            assert list(receipts)[-1] == "move"
    before, after, later = receipts.values()
    assert before == original and before.keys() == after.keys() == later.keys()
    key = SOURCE + ("session", 901, 31, "log", 41, "set", 52)
    assert [r[key][-1]["reps"] for r in receipts.values()] == [6, 7, 7]
    assert {r[key][0] for r in receipts.values()} == {1800000000, 1800086400}


def test_deleted_custom_exercise_is_silently_hidden(session):
    retained = observations([session])
    smaller = deepcopy(session)
    assert smaller["logs"].pop(1)["exercise_id"] == "u_70123"
    assert inspect_page({"data": [smaller]}) == "incomplete"
    smaller["exercise_count"] -= 1
    assert inspect_page({"data": [smaller]}) == "unverified"
    for rows, missing in [([smaller], 1), ([], 8), ([session], 0)]:
        seen = observations(rows)
        uncertain = retained.keys() - seen.keys()
        assert len(uncertain) == missing
        assert len(retained | seen) == 8


def action(status, body, delay=None, retried=False):
    if status == 401:
        return "stop authentication"
    if status == 403 and isinstance(body, dict):
        return {
            "entitlement_required": "restore Elite",
            "insufficient_scope": "stop scope",
            "forbidden_resource": "check owner",
        }.get(body.get("error"), "stop access")
    if status == 400:
        return "correct request"
    if not retried:
        if status == 429 and type(delay) is int and delay >= 0:
            return ("wait", delay)
        if 500 <= status < 600:
            return "retry once"
    return "stop"


@pytest.mark.parametrize(
    "status,body,expected",
    [
        (400, None, "correct request"),
        (400, {"errors": [{"error": "invalid_param"}]}, "correct request"),
        (400, {"error": "invalid_param"}, "correct request"),
        (401, {"error": "invalid_token"}, "stop authentication"),
        (403, {"error": "entitlement_required"}, "restore Elite"),
        (403, {"error": "insufficient_scope"}, "stop scope"),
        (403, {"error": "forbidden_resource"}, "check owner"),
        (403, {}, "stop access"),
        (302, None, "stop"),
        (404, None, "stop"),
        (429, None, "stop"),
        (503, None, "retry once"),
    ],
)
def test_failure_is_unavailable(status, body, expected):
    assert action(status, body) == expected


def test_account_backoff_and_shared_retry_budget():
    assert action(429, None, 120) == ("wait", 120)
    for delay in (-1, "bad", None):
        assert action(429, None, delay) == "stop"
    for status in (429, 500, 503):
        assert action(status, None, 120, retried=True) == "stop"
