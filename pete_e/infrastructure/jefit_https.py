"""Single-hop TLS. Existing reader and probe operations remain offline."""

from contextlib import closing
from dataclasses import dataclass
from http.client import HTTPSConnection
import re
import time

from requests.structures import CaseInsensitiveDict

from pete_e.domain.provider_connection import ConnectionUnavailable
from pete_e.infrastructure.jefit_connection import SESSIONS

MAX_BYTES = 1024 * 1024


@dataclass(frozen=True, repr=False)
class _Reply:
    status_code: int
    headers: CaseInsensitiveDict
    content: bytes


def _require_trial_authority():
    # Never route retained offline commands to the trial transport.
    raise ConnectionUnavailable("JEFIT trial authority and durable quota unavailable")


def _validate_request(request, allow_redirects):
    """No session, proxy, cookies, redirect handling or implicit retries."""
    match = re.fullmatch(
        re.escape(SESSIONS) + r"\?startDate=([0-9]{1,12})&endDate=([0-9]{1,12})",
        request.url,
    )
    if (
        allow_redirects is not False
        or request.method != "GET"
        or request.body is not None
        or set(request.headers) != {"Authorization"}
        or not match
        or not 0 < int(match[2]) - int(match[1]) <= 367 * 86400
    ):
        raise ConnectionUnavailable("Invalid JEFIT read")
    return f"/api/v2/user/sessions?startDate={match[1]}&endDate={match[2]}"


def protected_get(request, *, allow_redirects=False):
    path = _validate_request(request, allow_redirects)
    _require_trial_authority()
    return _exchange(path, request.headers, time.monotonic() + 20)


def _exchange(path, authorization, deadline):
    try:
        with closing(HTTPSConnection("www.jefit.com", timeout=5)) as conn:
            conn.request("GET", path, headers=dict(authorization))
            with conn.getresponse() as response:
                headers = CaseInsensitiveDict(response.getheaders())
                if (
                    len(headers) != len(response.getheaders())
                    or headers.get("Content-Encoding", "identity") != "identity"
                    or not re.fullmatch(
                        "[0-9]{1,10}", headers.get("Content-Length", "0")
                    )
                    or int(headers.get("Content-Length", "0")) > MAX_BYTES
                    or headers.get("Transfer-Encoding", "chunked").lower() != "chunked"
                    or ("Content-Length" in headers and "Transfer-Encoding" in headers)
                ):
                    raise ValueError
                body = bytearray()
                while True:
                    chunk = response.read1(min(16384, MAX_BYTES + 1 - len(body)))
                    body.extend(chunk)
                    if len(body) > MAX_BYTES or time.monotonic() > deadline:
                        raise ValueError
                    if not chunk:
                        break
                if int(headers.get("Content-Length", len(body))) != len(body):
                    raise ValueError
                return _Reply(response.status, headers, bytes(body))
    except Exception:
        pass
    raise ConnectionUnavailable("JEFIT transport unavailable")
