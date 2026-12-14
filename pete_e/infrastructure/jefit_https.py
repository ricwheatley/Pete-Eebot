"""Single-hop TLS. Existing reader and probe operations remain offline."""

from contextlib import closing, contextmanager, nullcontext
from dataclasses import dataclass
from http.client import HTTPSConnection
import os
import re
import signal
import threading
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


def _remaining(deadline):
    remaining = deadline - time.monotonic()
    if not 0 < remaining <= 20:
        raise TimeoutError
    return remaining


@contextmanager
def _capture_timer(deadline):
    # Dedicated Linux owner process only. The kernel terminates stalled
    # DNS, TLS and slow streams even when Python cannot regain control.
    # An interrupted process leaves the precommitted reservation unsettled.
    if (
        threading.current_thread() is not threading.main_thread()
        or "SSLKEYLOGFILE" in os.environ
        or signal.getsignal(signal.SIGALRM) != signal.SIG_DFL
        or signal.SIGALRM in signal.pthread_sigmask(signal.SIG_BLOCK, [])
        or signal.getitimer(signal.ITIMER_REAL) != (0, 0)
    ):
        raise ConnectionUnavailable("Exclusive capture timer unavailable")
    signal.setitimer(signal.ITIMER_REAL, _remaining(deadline))
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)


def _exchange(path, authorization, deadline, *, before_send=None):
    try:
        # The isolated trial already owns its process timer.
        timer = _capture_timer(deadline) if before_send is not None else nullcontext()
        with timer, closing(
            HTTPSConnection("www.jefit.com", timeout=min(5, _remaining(deadline)))
        ) as conn:
            # Explicit connect prevents a lazy handshake between the last
            # authorization check and the first authenticated write.
            conn.auto_open = False
            conn.connect()
            _remaining(deadline)
            if before_send is not None:
                before_send()
            _remaining(deadline)
            conn.request("GET", path, headers=dict(authorization))
            _remaining(deadline)
            with conn.getresponse() as response:
                _remaining(deadline)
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
                    _remaining(deadline)
                    chunk = response.read1(min(16384, MAX_BYTES + 1 - len(body)))
                    body.extend(chunk)
                    _remaining(deadline)
                    if len(body) > MAX_BYTES:
                        raise ValueError
                    if not chunk:
                        break
                if int(headers.get("Content-Length", len(body))) != len(body):
                    raise ValueError
                return _Reply(response.status, headers, bytes(body))
    except Exception:
        pass
    raise ConnectionUnavailable("JEFIT transport unavailable")
