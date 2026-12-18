"""Short-lived, process-local history for the browser chart only."""

from concurrent.futures import Future
from datetime import date
from threading import Lock
from time import monotonic
from typing import Any, Callable

from pete_e.domain.profile import UserProfile

History = list[dict[str, Any]]
Key = tuple[UserProfile, date, date]
HISTORY_DAYS = 365


class TrendHistory:
    """Share a fill between login, Today and a concurrent Trends request.

    The caller must resolve the profile before every lookup. Never retain a
    request, session, principal, rendered page or live coaching decision.
    """

    def __init__(self, clock: Callable[[], float] = monotonic):
        self.clock = clock
        self._lock = Lock()
        self._ready: dict[Key, tuple[float, History]] = {}
        self._pending: dict[Key, Future[History]] = {}

    def read(self, key: Key, load: Callable[[], History], *, warm: bool) -> History:
        with self._lock:
            now = self.clock()
            self._ready = {k: v for k, v in self._ready.items() if v[0] > now}
            if key in self._ready:
                return [] if warm else [row.copy() for row in self._ready[key][1]]
            pending = self._pending.get(key)
            if warm and (pending is not None or len(self._pending) >= 2):
                return []
            if pending is None:
                future: Future[History] = Future()
                self._pending[key] = future

        if pending is not None:
            return [row.copy() for row in pending.result(timeout=10)]

        try:
            rows = load()
            with self._lock:
                if len(self._ready) >= 16:
                    del self._ready[next(iter(self._ready))]
                self._ready[key] = (self.clock() + 120, rows)
            future.set_result(rows)
            return [] if warm else [row.copy() for row in rows]
        except Exception as exc:
            future.set_exception(exc)
            raise
        finally:
            with self._lock:
                del self._pending[key]
