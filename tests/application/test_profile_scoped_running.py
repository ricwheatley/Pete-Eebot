from __future__ import annotations

from datetime import date

import pytest

from pete_e.application.profile_running import ProfileRunningReader
from pete_e.domain.profile import UserProfile


TARGET = date(2026, 9, 5)


def _profile(profile_id: int | None) -> UserProfile:
    return UserProfile(
        id=profile_id,
        slug="settings" if profile_id is None else f"athlete-{profile_id}",
        display_name="Athlete",
    )


def test_reader_hands_the_exact_profile_to_the_scoped_source() -> None:
    class Source:
        def __init__(self) -> None:
            self.calls: list[tuple[object, ...]] = []

        def get_recent_running_workouts_for_profile(
            self,
            profile_id: int | None,
            *,
            days: int,
            end_date: date,
        ):
            self.calls.append((profile_id, days, end_date))
            return [
                {"workout_id": "run-a", "workout_date": end_date},
                {"workout_id": "run-b", "workout_date": end_date},
            ]

        def get_recent_running_workouts(self, **_kwargs):  # pragma: no cover - guard
            raise AssertionError("scoped running must not fall back to global history")

    source = Source()
    reader = ProfileRunningReader(source, _profile(41))

    rows = reader.get_recent_running_workouts(days=90, end_date=TARGET)

    assert source.calls == [(41, 90, TARGET)]
    assert [row["workout_id"] for row in rows] == ["run-a", "run-b"]
    assert reader.profile.id == 41


def test_settings_only_reader_uses_only_the_null_owner_lane() -> None:
    class Source:
        def get_recent_running_workouts_for_profile(
            self,
            profile_id: int | None,
            *,
            days: int,
            end_date: date,
        ):
            assert profile_id is None
            assert days == 1
            assert end_date == TARGET
            return [{"workout_id": "legacy"}]

    rows = ProfileRunningReader(Source(), _profile(None)).get_recent_running_workouts(
        days=0,
        end_date=TARGET,
    )

    assert rows == [{"workout_id": "legacy"}]


def test_required_reader_failure_propagates_without_a_global_retry() -> None:
    class Source:
        def get_recent_running_workouts_for_profile(self, *args, **kwargs):
            raise OSError("scoped store unavailable")

        def get_recent_running_workouts(self, **_kwargs):  # pragma: no cover - guard
            raise AssertionError("global history must never be queried")

    with pytest.raises(OSError, match="scoped store unavailable"):
        ProfileRunningReader(Source(), _profile(41)).get_recent_running_workouts(
            days=14,
            end_date=TARGET,
        )
