"""J02 identity probe only. No live transport or provider verification is configured."""

from datetime import date
import json
import re

import requests

from pete_e.domain.command_target import current_target
from pete_e.domain.provider_connection import ConnectionUnavailable

SESSIONS = "https://www.jefit.com/api/v2/user/sessions"


def _unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Ambiguous response")
    return result


def _sessions_request(binding, credentials, attest, params):
    pat = credentials["pat"]
    if set(credentials) != {"pat"} or not re.fullmatch(r"[a-zA-Z0-9._~+/-]+=*", pat):
        raise ValueError
    if attest(pat) != (binding.account_id, "read-only"):
        raise ValueError
    # Prepare one request without session defaults, netrc or a redirect loop.
    return requests.Request(
        "GET",
        SESSIONS,
        params=params,
        headers={"Authorization": f"Bearer {pat}"},
    ).prepare()


class JefitProbe:
    """Trusted offline dependencies. The guide does not specify PAT introspection."""

    def __init__(self, *, attest, transport, start, end):
        if not callable(transport):
            raise ConnectionUnavailable("Live JEFIT requests are disabled")
        if type(start) is not date or type(end) is not date or end < start:
            raise ValueError("Bounded JEFIT dates required")
        self._attest = attest
        self._transport = transport
        self._bounds = {"startDate": start.isoformat(), "endDate": end.isoformat()}

    def verify(self, binding, credentials, *, method="GET", url=SESSIONS):
        if method != "GET" or url != SESSIONS or binding.provider != "jefit":
            raise ConnectionUnavailable("Unsupported JEFIT request")
        try:
            request = _sessions_request(
                binding, credentials, self._attest, self._bounds
            )
            response = self._transport(request, allow_redirects=False)
            media_type = response.headers.get("content-type", "").partition(";")[0]
            if (
                response.status_code != 200
                or media_type.strip().lower() != "application/json"
                or len(response.content) > 1024 * 1024
            ):
                raise ValueError
            payload = json.loads(response.content, object_pairs_hook=_unique_fields)
            rows = payload["data"]
            if set(payload) != {"data"} or not isinstance(rows, list) or not rows:
                raise ValueError
            for row in rows:
                if any(
                    type(row[key]) is not int or row[key] <= 0
                    for key in ("id", "local_id")
                ):
                    raise ValueError
                owner = row["user_id"]
                if type(owner) is not int or str(owner) != binding.account_id:
                    raise ValueError
            return binding.account_id
        except Exception:
            # Do not retain provider exceptions (which may carry request headers).
            pass
        raise ConnectionUnavailable("JEFIT identity or read-only access unverified")


class JefitConnection:
    """Retain identity, never credentials or session data."""

    def __init__(self, access, probe):
        if probe is None:
            raise ConnectionUnavailable("JEFIT verification disabled")
        self._access = access
        self._probe = probe
        self._target = current_target()

    def verify_identity(self):
        if current_target() != self._target:
            raise ConnectionUnavailable("JEFIT command context changed")
        with self._access.lease():
            return self._probe.verify(self._access.binding, self._access.read_tokens())
