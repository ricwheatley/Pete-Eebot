from __future__ import annotations

from datetime import date

from pete_e.domain.daily_sync import (
    AppleHealthImportSummary,
    AppleHealthIngestResult,
    DailySyncService,
)
from pete_e.domain.wger_workouts import (
    WgerWorkoutImportSummary,
    WgerWorkoutIngestResult,
)
from pete_e.domain.profile import UserProfile


class _Repository:
    def __init__(self) -> None:
        self.refresh_days: list[int] = []
        self.actual_refreshes = 0
        self.withings_writes: list[tuple[str, int | None]] = []

    def save_withings_daily_for_profile(self, profile_id, **_kwargs):
        self.withings_writes.append(("daily", profile_id))
        return None

    def save_withings_measure_groups_for_profile(self, profile_id, **_kwargs):
        self.withings_writes.append(("raw", profile_id))
        return None

    def refresh_daily_summary(self, *, days: int):
        self.refresh_days.append(days)

    def refresh_actual_view(self):
        self.actual_refreshes += 1


class _Withings:
    def get_summary(self, *, days_back: int):  # noqa: ARG002
        return None


class _Apple:
    def __init__(self) -> None:
        self.profiles: list[UserProfile | None] = []

    def ingest(self, *, resolved_profile=None):
        self.profiles.append(resolved_profile)
        return AppleHealthIngestResult(
            success=True,
            summary=AppleHealthImportSummary((), 0, 0, 0, 0),
            statuses={"Apple Health": "ok"},
        )


class _ProfileService:
    def __init__(self, *, profile_id: int | None = 7, error: Exception | None = None):
        self.profile_id = profile_id
        self.error = error
        self.calls = 0

    def resolve_profile(self, *, principal):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return UserProfile(
            id=self.profile_id,
            slug="default",
            display_name="Default",
            is_default=True,
        )


class _Wger:
    def __init__(self, *, success: bool = True) -> None:
        self.success = success
        self.calls: list[tuple[date, date, bool]] = []

    def ingest(self, *, start_date: date, end_date: date, dry_run: bool = False):
        self.calls.append((start_date, end_date, dry_run))
        if not self.success:
            return WgerWorkoutIngestResult(
                success=False,
                failures=("Wger",),
                statuses={"Wger": "failed"},
            )
        return WgerWorkoutIngestResult(
            success=True,
            summary=WgerWorkoutImportSummary(start_date, end_date, 0, 0, 0, 0),
            statuses={"Wger": "ok"},
        )


def test_full_sync_reconciles_eight_calendar_dates_before_refreshing_views() -> None:
    repository = _Repository()
    wger = _Wger()
    service = DailySyncService(
        repository=repository,
        withings_source=_Withings(),
        apple_ingestor=_Apple(),
        wger_ingestor=wger,
        profile_service=_ProfileService(),
        clock=lambda: date(2026, 8, 23),
    )

    result = service.run_full(days=3)

    assert result.success is True
    assert wger.calls == [(date(2026, 8, 16), date(2026, 8, 23), False)]
    assert repository.refresh_days == [7]
    assert repository.actual_refreshes == 1
    assert result.statuses == {
        "Withings": "ok",
        "Apple Health": "ok",
        "Wger": "ok",
        "Database": "ok",
    }


def test_full_sync_does_not_refresh_derived_views_after_wger_failure() -> None:
    repository = _Repository()
    service = DailySyncService(
        repository=repository,
        withings_source=_Withings(),
        apple_ingestor=_Apple(),
        wger_ingestor=_Wger(success=False),
        profile_service=_ProfileService(),
        clock=lambda: date(2026, 8, 23),
    )

    result = service.run_full(days=3)

    assert result.success is False
    assert result.failures == ("Wger",)
    assert result.statuses["Database"] == "skipped"
    assert repository.refresh_days == []
    assert repository.actual_refreshes == 0


def test_wger_only_sync_uses_explicit_window_before_refreshing_views() -> None:
    repository = _Repository()
    wger = _Wger()
    service = DailySyncService(
        repository=repository,
        withings_source=_Withings(),
        apple_ingestor=_Apple(),
        wger_ingestor=wger,
        profile_service=_ProfileService(),
        clock=lambda: date(2026, 8, 23),
    )

    result = service.run_wger_only(
        start_date=date(2026, 8, 17),
        end_date=date(2026, 8, 23),
    )

    assert result.success is True
    assert wger.calls == [(date(2026, 8, 17), date(2026, 8, 23), False)]
    assert repository.refresh_days == [8]
    assert repository.actual_refreshes == 1
    assert result.statuses == {"Wger": "ok", "Database": "ok"}


def test_full_health_sync_resolves_once_and_writes_both_sources_to_same_lane() -> None:
    class _OneWithingsDay:
        def get_summary(self, *, days_back: int):
            if days_back:
                return None
            return {
                "date": "2026-08-23",
                "weight": 80.0,
                "measure_groups": [{"grpid": 1}],
            }

    repository = _Repository()
    apple = _Apple()
    profiles = _ProfileService(profile_id=17)
    service = DailySyncService(
        repository=repository,
        withings_source=_OneWithingsDay(),
        apple_ingestor=apple,
        wger_ingestor=_Wger(),
        profile_service=profiles,
        clock=lambda: date(2026, 8, 23),
    )

    assert service.run_full(days=1).success is True
    assert profiles.calls == 1
    assert repository.withings_writes == [("daily", 17), ("raw", 17)]
    assert [profile.id for profile in apple.profiles if profile is not None] == [17]


def test_settings_only_health_sync_writes_only_null_owned_lane() -> None:
    class _OneWithingsDay:
        def get_summary(self, *, days_back: int):
            return {
                "date": "2026-08-23",
                "weight": 80.0,
                "measure_groups": [{"grpid": 1}],
            }

    repository = _Repository()
    apple = _Apple()
    service = DailySyncService(
        repository=repository,
        withings_source=_OneWithingsDay(),
        apple_ingestor=apple,
        wger_ingestor=_Wger(),
        profile_service=_ProfileService(profile_id=None),
        clock=lambda: date(2026, 8, 23),
    )

    assert service.run_full(days=1).success is True
    assert repository.withings_writes == [("daily", None), ("raw", None)]
    assert apple.profiles[0] is not None and apple.profiles[0].id is None


def test_health_profile_resolution_failure_fails_closed_before_any_source_write() -> None:
    repository = _Repository()
    apple = _Apple()
    wger = _Wger()
    service = DailySyncService(
        repository=repository,
        withings_source=_Withings(),
        apple_ingestor=apple,
        wger_ingestor=wger,
        profile_service=_ProfileService(error=OSError("profile store offline")),
        clock=lambda: date(2026, 8, 23),
    )

    result = service.run_full(days=1)

    assert result.success is False
    assert result.failures == ("Health profile",)
    assert repository.withings_writes == []
    assert apple.profiles == []
    assert wger.calls == []


def test_scoped_health_persistence_failure_never_retries_in_legacy_lane() -> None:
    class _FailingScopedRepository(_Repository):
        def __init__(self) -> None:
            super().__init__()
            self.legacy_writes = 0

        def save_withings_daily_for_profile(self, profile_id, **_kwargs):
            raise OSError(f"scoped write failed for {profile_id}")

        def save_withings_daily(self, *_args, **_kwargs):
            self.legacy_writes += 1
            raise AssertionError("legacy health persistence must not be queried")

    class _OneWithingsDay:
        def get_summary(self, *, days_back: int):
            return {"date": "2026-08-23", "weight": 80.0, "measure_groups": []}

    repository = _FailingScopedRepository()
    service = DailySyncService(
        repository=repository,
        withings_source=_OneWithingsDay(),
        apple_ingestor=_Apple(),
        wger_ingestor=_Wger(),
        profile_service=_ProfileService(profile_id=17),
        clock=lambda: date(2026, 8, 23),
    )

    result = service.run_withings_only(days=1)

    assert result.success is False
    assert result.failures == ("Withings",)
    assert repository.legacy_writes == 0
    assert repository.refresh_days == []
