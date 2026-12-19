"""Request-local Trends timings. Never collect SQL, parameters or results."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from time import perf_counter


@dataclass
class Timings:
    cache: str = "bypass"
    age_seconds: int = 0
    failed: list[str] = field(default_factory=list)
    durations: dict[str, float] = field(default_factory=dict)

    def report(self):
        return {
            "cache": self.cache,
            "age_seconds": self.age_seconds,
            "failed": list(self.failed),
            "ms": {name: round(value, 2) for name, value in self.durations.items()},
        }


_current: ContextVar[Timings | None] = ContextVar("trend_timings", default=None)
_stage: ContextVar[str] = ContextVar("trend_stage", default="history")


@contextmanager
def capture():
    timings = Timings()
    token = _current.set(timings)
    try:
        yield timings
    finally:
        _current.reset(token)


def cache(outcome: str, age: float = 0) -> None:
    timings = _current.get()
    if timings is not None:
        timings.cache = outcome
        timings.age_seconds = int(age)


@contextmanager
def measure(name: str, *, stage: bool = False):
    """Stage totals include their nested reads, including pool and fetch time."""
    timings = _current.get()
    if timings is None:
        yield
        return
    token = _stage.set(name) if stage else None
    key = name if stage else f"{_stage.get()}_{name}"
    started = perf_counter()
    try:
        yield
    except Exception:
        timings.failed.append(key)
        raise
    finally:
        elapsed = (perf_counter() - started) * 1000
        timings.durations[key] = timings.durations.get(key, 0) + elapsed
        if token is not None:
            _stage.reset(token)
