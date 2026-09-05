"""Profile-scoped structured running observations for coaching decisions."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date
from typing import Any, cast

from pete_e.domain.profile import UserProfile


class ProfileRunningReadError(RuntimeError):
    """Raised when exact profile-aware running persistence is unavailable."""


class ProfileRunningReader:
    """Read provider workouts from exactly one authorized ownership scope.

    This boundary intentionally knows only the dedicated profile-aware DAL read.
    It never retries through the unrestricted legacy workout history method.
    """

    def __init__(self, dal: object, profile: UserProfile) -> None:
        self._dal = dal
        self._profile = profile

    @property
    def profile(self) -> UserProfile:
        return self._profile

    def get_recent_running_workouts(
        self,
        *,
        days: int,
        end_date: date,
    ) -> list[dict[str, Any]]:
        loader = getattr(
            self._dal,
            "get_recent_running_workouts_for_profile",
            None,
        )
        if not callable(loader):
            raise ProfileRunningReadError(
                "Profile-aware structured running persistence is unavailable."
            )
        rows = loader(
            self._profile.id,
            days=max(1, int(days)),
            end_date=end_date,
        )
        return [
            dict(row)
            for row in cast(Iterable[Mapping[str, Any]], rows or ())
            if isinstance(row, Mapping)
        ]


__all__ = ["ProfileRunningReadError", "ProfileRunningReader"]
