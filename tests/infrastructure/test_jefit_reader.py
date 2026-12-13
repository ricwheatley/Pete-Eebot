"""All request shapes, proofs and clocks here are synthetic."""

from dataclasses import replace
from datetime import date, datetime, timezone
from types import SimpleNamespace
import json

import pytest

from pete_e.domain.jefit_import import bounds, window
from pete_e.infrastructure.jefit_reader import AccountBudget, OfflineSessionsReader
from tests.infrastructure.test_jefit_rest_contract import ROOT
from tests.infrastructure.test_jefit_connection import SOURCE

DAY = date(2027, 1, 15)
DATES = window("UTC", mode="range", start=DAY, end=DAY)
LOW, HIGH = bounds(DAY, DAY, "UTC")


def session(offset=0):
    row = json.loads((ROOT / "sessions.json").read_text())["data"][0]
    row["id"] += offset
    row["local_id"] += offset
    for log in row["logs"]:
        log.update(session_id=row["id"], local_session_id=row["local_id"])
    return row


def page(*rows, status=200, headers=None, **fields):
    body = dict(data=rows, page=1, pages=1, total=len(rows), snapshot="same")
    body.update(fields)
    return SimpleNamespace(
        status_code=status,
        headers={"content-type": "application/json", **(headers or {})},
        content=json.dumps(body).encode(),
    )


class Harness:
    def __init__(self, *responses, limit=20):
        self.responses = iter(responses)
        self.calls = []
        self.waits = []
        self.proofs = []
        self.budget = AccountBudget(
            limit, clock=lambda: sum(self.waits), sleep=self.waits.append
        )
        self.reader = OfflineSessionsReader(
            transport=self.send, attest=self.attest, budget=self.budget
        )

    def attest(self, pat):
        self.proofs.append(pat)
        return "701", "read-only"

    def send(self, request, *, allow_redirects):
        self.calls.append(request.url)
        if (
            request.method != "GET"
            or allow_redirects
            or request.headers["Authorization"] != "Bearer first"
        ):
            pytest.fail("Unexpected request")
        return next(self.responses)

    def read(self):
        return self.reader.read_under_lease(
            replace(SOURCE, connected=True),
            SimpleNamespace(read=lambda _: {"pat": "first"}),
            DATES,
            LOW,
            HIGH,
        )


@pytest.mark.parametrize(
    "day,hours", [(date(2026, 3, 29), 23), (date(2026, 10, 25), 25)]
)
def test_source_midnights(day, hours):
    a, b = bounds(day, day, "Europe/London")
    assert b - a == hours * 3600
    with pytest.raises(ValueError):
        bounds(date(2011, 12, 30), date(2011, 12, 30), "Pacific/Apia")


@pytest.mark.parametrize(
    "mode,size,options",
    [
        ("daily", 7, {}),
        ("weekly", 30, {}),
        ("initial", 90, {}),
        ("daily", 3, {"daily_days": 3}),
        ("weekly", 5, {"weekly_days": 5}),
        ("initial", 366, {"initial_days": 366}),
    ],
)
def test_selection(mode, size, options):
    p = window(
        "America/Los_Angeles",
        mode=mode,
        now=datetime(2027, 1, 16, 1, tzinfo=timezone.utc),
        **options,
    )
    assert p["end"] == DAY.isoformat()
    assert (DAY - date.fromisoformat(p["start"])).days == size - 1


@pytest.mark.parametrize(
    "options",
    [
        dict(mode="range", start=DAY),
        dict(mode="range", start=DAY, end=date(2027, 1, 14)),
        dict(mode="initial", initial_days=367),
        dict(mode="daily", daily_days=True),
        dict(mode="weekly", weekly_days=0),
    ],
)
def test_unbounded(options):
    with pytest.raises(ValueError):
        window("UTC", **options)


def test_pages_retry_and_quota():
    h = Harness(
        page(status=429, headers={"Retry-After": "12"}),
        page(session(), pages=2, total=2),
        page(session(1), page=2, pages=2, total=2),
        limit=3,
    )
    rows, coverage, reason = h.read()
    assert (len(rows), coverage, reason) == (2, "partial", None)
    assert h.waits == [12] and h.proofs == ["first"] * 3
    assert h.calls == [
        f"https://www.jefit.com/api/v2/user/sessions?startDate=2027-01-15&endDate=2027-01-15&page={i}"
        for i in (1, 1, 2)
    ]
    assert h.read() == ([], "unavailable", "limit")
    assert h.budget.reserve("702")


@pytest.mark.parametrize("delay", [None, "", "-1", "1.2", "61", "many"])
def test_throttle_stops_account(delay):
    h = Harness(page(status=429, headers={"Retry-After": delay}), page())
    assert h.read() == h.read() == ([], "unavailable", "limit")
    assert len(h.calls) == 1 and not h.waits


@pytest.mark.parametrize("status", [400, 401, 403, 404, 301, 500, 503])
def test_failures(status):
    h = Harness(page(status=status), page(status=status), page())
    assert h.read()[1] == "unavailable"
    assert len(h.calls) == (2 if status >= 500 else 1)


def test_shared_retry():
    h = Harness(
        page(status=500), page(status=429, headers={"Retry-After": "5"}), page()
    )
    assert h.read()[1] == "unavailable"
    assert h.read()[2] == "limit" and len(h.calls) == 2
    assert Harness(page(status=503), page()).read() == ([], "empty", None)


@pytest.mark.parametrize(
    "last",
    [
        page(session(1), page=2, pages=2, total=2, snapshot="changed"),
        page(session(1), pages=2, total=2),
        page(session(), page=2, pages=2, total=2),
        page(dict(session(1), user_id=702), page=2, pages=2, total=2),
        page(status=403),
        page(session(1), page=2, pages=2, total=3),
    ],
)
def test_invalid_later_page_discarded(last):
    assert Harness(page(session(), pages=2, total=2), last).read()[:2] == (
        [],
        "unavailable",
    )


@pytest.mark.parametrize(
    "bad",
    [
        page(session(), page=True),
        page(session(), next="https://other.invalid"),
        page(session(), total=0),
        page(session(), pages=17, total=18),
        page(session(), headers={"content-type": "text/html"}),
        page(dict(session(), date=int(HIGH))),
        page(dict(session(), date=int(LOW) - 1)),
    ],
)
def test_invalid_first_page(bad):
    assert Harness(bad).read() == ([], "unavailable", "malformed")


def test_nested_window_and_shape():
    row = session()
    row["date"] = int(LOW)
    assert Harness(page(row)).read()[1] == "partial"
    row["logs"][0]["log_sets"][0]["date"] = int(HIGH)
    assert Harness(page(row)).read()[2] == "malformed"
    assert Harness(page(dict(session(), logs=[]))).read() == (
        [],
        "partial",
        "truncated",
    )
    for content in (b'{"data":[],"data":[]}', b"x" * 1048577, b"{"):
        response = page()
        response.content = content
        assert Harness(response).read()[1] == "unavailable"


def test_scope_rechecked_after_throttling_and_duplicate_children():
    h = Harness(page(status=429, headers={"Retry-After": "3"}), page())
    h.reader.attest = lambda pat: ("701", "read-only" if not h.waits else None)
    assert h.read() == ([], "unavailable", "access")
    assert len(h.calls) == 1
    row = session()
    sets = row["logs"][0]["log_sets"]
    sets.append(sets[0])
    assert Harness(page(row)).read()[2] == "malformed"


def test_lapse_and_sanitized_failure():
    assert Harness(page(status=403, error="entitlement_required")).read() == (
        [],
        "unavailable",
        "entitlement_required",
    )

    def timeout(*args, **kwargs):
        raise TimeoutError("synthetic sensitive detail")

    h = Harness()
    h.reader.transport = timeout
    assert h.read() == ([], "unavailable", "malformed")
