"""Shared bounded retry policy with separate synthetic and observed protocols."""

from collections import defaultdict, deque
from datetime import date
from decimal import Decimal
import json
import re
import time

from pete_e.domain.jefit_evidence import observations
from pete_e.domain.jefit_import import bounds
from pete_e.infrastructure.jefit_https import protected_get, MAX_BYTES
from pete_e.infrastructure.jefit_connection import _sessions_request, _unique_fields


class AccountBudget:
    """One per offline harness. Call only inside the serial account lease."""

    def __init__(self, per_minute, *, clock=time.monotonic, sleep=time.sleep):
        if type(per_minute) is not int or per_minute < 1:
            raise ValueError("Supply an explicit synthetic account limit")
        self.limit = per_minute
        self.clock = clock
        self.sleep = sleep
        self.calls = defaultdict(deque)
        self.blocked = defaultdict(float)

    def reserve(self, account):
        now = self.clock()
        calls = self.calls[account]
        while calls and calls[0] <= now - 60:
            calls.popleft()
        if len(calls) >= self.limit or now < self.blocked[account]:
            return False
        calls.append(now)
        return True

    def throttle(self, account, header, retry):
        delay = (
            int(header)
            if isinstance(header, str) and re.fullmatch("[0-9]{1,9}", header)
            else float("inf")
        )
        self.blocked[account] = self.clock() + delay
        if not retry or delay > 60:
            return False
        self.sleep(delay)
        return True


def _invalid(_):
    raise ValueError("Invalid number")


def _decimal(text):
    value = Decimal(text)
    if not value.is_finite() or abs(value.adjusted()) > 100:
        raise ValueError
    return value


def _body(response):
    media = response.headers.get("content-type", "").partition(";")[0].strip().lower()
    if media != "application/json" or len(response.content) > MAX_BYTES:
        raise ValueError
    body = json.loads(
        response.content.decode("utf8"),
        object_pairs_hook=_unique_fields,
        parse_float=_decimal,
        parse_constant=_invalid,
    )
    return body


def _page(response, number, expected, count):
    body = _body(response)
    if not isinstance(body, dict) or set(body) != {
        "data",
        "page",
        "pages",
        "total",
        "snapshot",
    }:
        raise ValueError
    rows = body["data"]
    pages, total, snapshot = body["pages"], body["total"], body["snapshot"]
    metadata = (pages, total, snapshot)
    if (
        any(type(body[key]) is not int for key in ("page", "pages", "total"))
        or body["page"] != number
        or not number <= pages <= 16
        or not re.fullmatch("[a-zA-Z0-9_-]{1,64}", snapshot)
        or expected is not None
        and metadata != expected
        or not isinstance(rows, list)
        or (not rows and (pages != 1 or total != 0))
        or count + len(rows) > total
        or (number == pages) != (count + len(rows) == total)
    ):
        raise ValueError
    return rows, metadata


def _failure(response):
    if response.status_code == 403 and len(response.content) <= MAX_BYTES:
        try:
            error = json.loads(response.content, object_pairs_hook=_unique_fields)[
                "error"
            ]
            if error in (
                "entitlement_required",
                "insufficient_scope",
                "forbidden_resource",
            ):
                return error
        except (ValueError, TypeError, KeyError, RecursionError):
            pass
    return "access" if response.status_code in (401, 403) else "missing_page"


def _validate(rows, account, ids, local_ids, lower, upper, *, observed=False):
    for row in rows:
        if type(row.get("user_id")) is not int or str(row["user_id"]) != account:
            return "access"
    projected = observations(rows, account)
    if len(projected) != len(rows):
        raise ValueError
    for raw, (facts, issues) in zip(rows, projected, strict=True):
        if facts["id"] in ids or facts["local_id"] in local_ids:
            raise ValueError
        ids.add(facts["id"])
        local_ids.add(facts["local_id"])
        audit_only = (
            {"missing_metric", "unsupported_metric", "set_type"} if observed else set()
        )
        if set(issues) - audit_only or type(facts["exercise_count"]) is not int:
            return "truncated"
        if len(raw["logs"]) != len(facts["logs"]) or any(
            len(original["log_sets"]) != len(log["log_sets"])
            for original, log in zip(raw["logs"], facts["logs"], strict=True)
        ):
            raise ValueError
        if observed:
            for log in facts["logs"]:
                sets = log["log_sets"]
                if (
                    len({item["index"] for item in sets}) != len(sets)
                    or not log.get("record_type")
                    or any(
                        not item.get("type")
                        or (
                            item.get("reps") is not None
                            and type(item["reps"]) is not int
                        )
                        for item in sets
                    )
                ):
                    raise ValueError
        for item in [
            facts,
            *facts["logs"],
            *(s for log in facts["logs"] for s in log["log_sets"]),
        ]:
            if not lower <= item["date"] < upper:
                raise ValueError
    return None


class OfflineSessionsReader:
    def __init__(self, *, transport, attest, budget):
        self.transport = transport
        self.attest = attest
        self.budget = budget

    retry_once = True
    observed = False
    parse = staticmethod(_page)

    def query(self, parameters, lower, upper, number, zone):
        return {
            "startDate": parameters["start"],
            "endDate": parameters["end"],
            "page": number,
        }

    def read_under_lease(self, binding, credentials, parameters, lower, upper):
        """Internal adapter called only under the evidence repository lease."""
        if binding.provider != "jefit" or not binding.connected:
            return [], "unavailable", "access"
        account = binding.account_id
        retry = self.retry_once
        number = 1
        expected = None
        result = []
        ids = set()
        local_ids = set()
        stale = False
        while True:
            try:
                request = _sessions_request(
                    binding,
                    credentials.read(binding),
                    self.attest,
                    self.query(parameters, lower, upper, number, binding.timezone_name),
                )
            except Exception:
                return [], "unavailable", "access"
            if not self.budget.reserve(account):
                return [], "unavailable", "limit"
            try:
                response = self.transport(request, allow_redirects=False)
                status = response.status_code
                if type(status) is not int:
                    raise ValueError
                if status == 429:
                    if not self.budget.throttle(
                        account, response.headers.get("Retry-After"), retry
                    ):
                        return [], "unavailable", "limit"
                    retry = False
                    continue
                if retry and 500 <= status <= 599:
                    retry = False
                    continue
                if status != 200:
                    return [], "unavailable", _failure(response)
                stale |= response.headers.get("Age", "0") != "0"
                rows, expected = self.parse(response, number, expected, len(result))
                issue = _validate(
                    rows, account, ids, local_ids, lower, upper, observed=self.observed
                )
                if issue:
                    return (
                        [],
                        "partial" if issue == "truncated" else "unavailable",
                        issue,
                    )
                result.extend(rows)
                if number == expected[0]:
                    if stale:
                        return result, "stale", "cache"
                    return result, "partial" if result else "empty", None
                number += 1
            except Exception:
                # Neither a transport exception nor a rejected page escapes the adapter.
                return [], "unavailable", "malformed"


class SessionsReader(OfflineSessionsReader):
    """Operator-observed envelope. Only injected doubles can run today."""

    observed = True

    def __init__(self, *, attest, budget, transport=protected_get):
        super().__init__(transport=transport, attest=attest, budget=budget)

    def query(self, parameters, lower, upper, number, zone):
        expected = bounds(
            *(date.fromisoformat(parameters[k]) for k in ("start", "end")), zone
        )
        if expected != (lower, upper) or number != 1:
            raise ValueError
        return {"startDate": int(lower), "endDate": int(upper)}

    @staticmethod
    def parse(response, number, expected, count):
        body = _body(response)
        if (
            not isinstance(body, dict)
            or set(body) != {"data"}
            or not isinstance(body["data"], list)
            or any(
                k.lower() in {"link", "content-range", "x-next-page", "x-total-count"}
                or any(hint in k.lower() for hint in ("pagin", "page", "cursor"))
                for k in response.headers
            )
        ):
            raise ValueError
        return body["data"], (1,)
