"""Process-pinned build identity and bounded, non-executable deployment evidence."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import re
import stat

from pete_e.package_resources import package_resource


@dataclass(frozen=True)
class Build:
    sha: str
    stamped: int


def read_build() -> Build | None:
    try:
        with package_resource("resources", "build.txt").open("rb") as stream:
            match = re.fullmatch(rb"([0-9a-f]{40}) ([1-9][0-9]{9})\n", stream.read(80))
        if match and match[1] != b"0" * 40:
            return Build(match[1].decode("ascii"), int(match[2]))
    except (OSError, ValueError):
        pass
    return None


# Import during API startup. Never infer process identity from a live checkout.
RUNNING_BUILD = read_build()


def receipt_path() -> Path:
    return Path.home() / ".local" / "state" / "pete_e" / "schedule.check"


@dataclass(frozen=True)
class ScheduleCheck:
    state: str
    checked: datetime | None = None
    stale: bool = False


def read_schedule(build: Build | None, now: datetime) -> ScheduleCheck:
    unknown = ScheduleCheck("Unavailable")
    if not build:
        return unknown
    try:
        fd = os.open(receipt_path(), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            meta = os.fstat(stream.fileno())
            if (
                not stat.S_ISREG(meta.st_mode)
                or meta.st_uid != os.getuid()
                or meta.st_mode & 0o077
            ):
                return unknown
            match = re.fullmatch(
                rb"([0-9a-f]{40}) ([1-9][0-9]{9}) ([1-9][0-9]{9}) (match|mismatch|unknown)\n",
                stream.read(128),
            )
        if not match:
            return unknown
        if Build(match[1].decode("ascii"), int(match[2])) != build:
            return ScheduleCheck("Different build")
        checked = datetime.fromtimestamp(int(match[3]), timezone.utc)
        if int(match[3]) < build.stamped or checked > now:
            return unknown
        label = {
            b"match": "Matched",
            b"mismatch": "Mismatch",
            b"unknown": "Unavailable",
        }
        return ScheduleCheck(
            label[match[4]], checked, now - checked >= timedelta(days=1)
        )
    except (OSError, ValueError, RuntimeError, AttributeError):
        return unknown
