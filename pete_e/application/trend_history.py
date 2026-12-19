"""Bounded, process-local health history for the browser chart only."""

from concurrent.futures import Future
from dataclasses import dataclass
from datetime import date, timedelta
from threading import Lock
from time import monotonic
from typing import Any, Callable

from pete_e import trend_timing
from pete_e.domain.profile import UserProfile

History = list[dict[str, Any]]
Key = tuple[UserProfile, date, date]
HISTORY_DAYS = 365
DEFAULT_CHART_DAYS = 28
CHART_WINDOWS = (DEFAULT_CHART_DAYS, 90, 180, HISTORY_DAYS)
RECENT_DAYS = 7
RECENT_SECONDS = 120
FULL_SECONDS = 30 * 60


@dataclass(frozen=True)
class _Entry:
    full_at: float
    recent_at: float
    rows: History


class TrendHistory:
    """Share a fill between login, Today and a concurrent Trends request.

    The caller must resolve the profile before every lookup. Never retain a
    request, session, principal, rendered page or live coaching decision.
    """

    def __init__(self, clock: Callable[[], float] = monotonic):
        self.clock = clock
        self._lock = Lock()
        self._ready: dict[Key, _Entry] = {}
        self._pending: dict[Key, Future[History]] = {}

    def read(
        self,
        key: Key,
        load: Callable[[], History],
        *,
        warm: bool,
        recent: Callable[[date], History] | None = None,
    ) -> History:
        with self._lock:
            now = self.clock()
            self._ready = {
                k: v for k, v in self._ready.items() if now - v.full_at < FULL_SECONDS
            }
            entry = self._ready.get(key)
            if entry and now - entry.recent_at < RECENT_SECONDS:
                trend_timing.cache("hit", now - entry.full_at)
                return [] if warm else [row.copy() for row in entry.rows]
            pending = self._pending.get(key)
            if warm and (pending is not None or len(self._pending) >= 2):
                trend_timing.cache("skipped")
                return []
            if pending is None:
                future: Future[History] = Future()
                self._pending[key] = future

        if pending is not None:
            trend_timing.cache("wait")
            with trend_timing.measure("wait"):
                return [row.copy() for row in pending.result(timeout=10)]

        try:
            if entry and recent is not None:
                # Replace the entire recent window, including corrections and
                # deleted days. Partial fills never extend the full-read deadline.
                trend_timing.cache("recent", now - entry.full_at)
                cutoff = key[2] - timedelta(days=RECENT_DAYS - 1)
                rows = [row for row in entry.rows if row["date"] < cutoff]
                rows.extend(recent(cutoff))
                full_at = entry.full_at
            else:
                trend_timing.cache("full")
                rows = load()
                full_at = self.clock()
            with self._lock:
                if key not in self._ready and len(self._ready) >= 16:
                    del self._ready[next(iter(self._ready))]
                self._ready[key] = _Entry(full_at, self.clock(), rows)
            future.set_result(rows)
            return [] if warm else [row.copy() for row in rows]
        except Exception as exc:
            future.set_exception(exc)
            raise
        finally:
            with self._lock:
                del self._pending[key]
