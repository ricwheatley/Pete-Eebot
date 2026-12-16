from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable, List, Optional
from types import SimpleNamespace
from dropbox.exceptions import DropboxException
from dropbox.files import FileMetadata
from pete_e.domain.provider_connection import ConnectionUnavailable
import pytest

from pete_e.infrastructure import apple_dropbox_client
from pete_e.infrastructure.apple_dropbox_client import AppleDropboxClient


def _s02_sentinel(*parts: str) -> str:
    return "-".join(("s02", "generated", *parts))


def _make_file(path: str, modified: datetime) -> FileMetadata:
    name = path.split("/")[-1]
    return FileMetadata(name=name, path_display=path, client_modified=modified)
    """Perform make file."""


class FakeDropbox:
    def __init__(
        self,
        initial_results: Iterable[object],
        incremental_results: Optional[Iterable[object]] = None,
        incremental_exception: Optional[DropboxException] = None,
    ) -> None:
        self._initial_results: List[object] = list(initial_results)
        self._incremental_results: List[object] = list(incremental_results or [])
        self._incremental_exception = incremental_exception
        self.list_calls = 0
        self.continue_calls = 0
        self._initial_index = 0
        self._incremental_index = 0
        self._serving_initial = False
        """Initialize this object."""

    def files_list_folder(self, folder_path: str, recursive: bool = False) -> object:
        del folder_path, recursive
        if self._initial_index >= len(self._initial_results):
            raise AssertionError("No initial results remaining")
        self.list_calls += 1
        self._serving_initial = True
        result = self._initial_results[self._initial_index]
        self._initial_index += 1
        if not result.has_more:
            self._serving_initial = False
        return result
        """Perform files list folder."""

    def files_list_folder_continue(self, cursor: str) -> object:
        del cursor
        self.continue_calls += 1
        if self._serving_initial:
            if self._initial_index >= len(self._initial_results):
                raise AssertionError(
                    "No continuation results remaining for initial listing"
                )
            result = self._initial_results[self._initial_index]
            self._initial_index += 1
            if not result.has_more:
                self._serving_initial = False
            return result

        if self._incremental_exception is not None:
            raise self._incremental_exception

        if self._incremental_index >= len(self._incremental_results):
            return SimpleNamespace(entries=[], cursor="", has_more=False)

        result = self._incremental_results[self._incremental_index]
        self._incremental_index += 1
        return result
        """Perform files list folder continue."""

    """Represent FakeDropbox."""


def _build_client(fake_dbx: FakeDropbox) -> AppleDropboxClient:
    client = AppleDropboxClient.__new__(AppleDropboxClient)
    client.binding = None
    client.dbx = fake_dbx
    client.health_metrics_path = "/metrics"
    client.workouts_path = "/workouts"
    client._request_timeout = 30.0
    client._account_display_name = None
    client._folder_cursors = {}
    client._folder_latest_sync = {}
    return client
    """Perform build client."""


def test_constructor_unwraps_credentials_only_for_dropbox_sdk(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    sentinels = {
        "app_key": _s02_sentinel("dropbox", "app", "key"),
        "app_secret": _s02_sentinel("dropbox", "app", "secret"),
        "oauth2_refresh_token": _s02_sentinel("dropbox", "refresh"),
    }
    access = SimpleNamespace(
        binding=SimpleNamespace(
            account_id="dbid:" + "A" * 35,
            namespace_id="123",
            health_folder="/health",
            workouts_folder="/workouts",
            health_folder_id="id:health",
            workouts_folder_id="id:workouts",
        )
    )
    captured: dict[str, Any] = {}

    class CapturingDropbox:
        def __init__(self, **kwargs: Any) -> None:
            captured.update(kwargs)

        def users_get_current_account(self) -> SimpleNamespace:
            return SimpleNamespace(
                name=SimpleNamespace(display_name="S02 Test Account"),
                account_id="dbid:" + "A" * 35,
                root_info=SimpleNamespace(root_namespace_id="123"),
            )

        def with_path_root(self, root):
            return self

        def files_get_metadata(self, path):
            from dropbox.files import FolderMetadata

            return FolderMetadata(name=path[1:], id="id:" + path[1:], path_lower=path)

    monkeypatch.setattr(apple_dropbox_client.dropbox, "Dropbox", CapturingDropbox)

    client = AppleDropboxClient(
        request_timeout=12.5,
        connection_access=access,
        credentials=dict(
            app_key=sentinels["app_key"],
            app_secret=sentinels["app_secret"],
            refresh_token=sentinels["oauth2_refresh_token"],
        ),
    )

    assert captured.pop("scope") == apple_dropbox_client.READ_SCOPES
    assert captured.pop("session").hooks["response"]
    assert captured == {**sentinels, "timeout": 12.5}
    assert client.health_metrics_path == "/health"
    assert client.workouts_path == "/workouts"
    assert all(sentinel not in caplog.text for sentinel in sentinels.values())


def test_constructor_rejects_global_fallback():
    with pytest.raises(ConnectionUnavailable):
        AppleDropboxClient()


def test_find_new_export_files_uses_incremental_listing() -> None:
    folder = "/metrics"
    first_mod = datetime(2024, 1, 2, tzinfo=timezone.utc)
    second_mod = datetime(2024, 1, 3, tzinfo=timezone.utc)

    initial_listing = [
        SimpleNamespace(
            entries=[_make_file(f"{folder}/HealthAutoExport-20240102.json", first_mod)],
            cursor="cursor-initial",
            has_more=False,
        )
    ]
    incremental_listing = [
        SimpleNamespace(
            entries=[
                _make_file(f"{folder}/HealthAutoExport-20240103.json", second_mod)
            ],
            cursor="cursor-incremental",
            has_more=False,
        )
    ]
    fake_dbx = FakeDropbox(initial_listing, incremental_listing)
    client = _build_client(fake_dbx)

    since = datetime(2024, 1, 1, tzinfo=timezone.utc)
    first_run = client.find_new_export_files(folder, since)

    assert first_run == [(first_mod, f"{folder}/HealthAutoExport-20240102.json")]
    assert fake_dbx.list_calls == 1
    assert fake_dbx.continue_calls == 0
    assert client._folder_cursors[folder] == "cursor-initial"
    assert client._folder_latest_sync[folder] == first_mod

    second_run = client.find_new_export_files(
        folder, client._folder_latest_sync[folder]
    )

    assert second_run == [(second_mod, f"{folder}/HealthAutoExport-20240103.json")]
    assert fake_dbx.list_calls == 1  # no additional full scans
    assert fake_dbx.continue_calls == 1
    assert client._folder_cursors[folder] == "cursor-incremental"
    assert client._folder_latest_sync[folder] == second_mod
    """Perform test find new export files uses incremental listing."""


def test_find_new_export_files_falls_back_on_cursor_error() -> None:
    folder = "/metrics"
    previous_sync = datetime(2024, 1, 2, tzinfo=timezone.utc)
    new_mod = datetime(2024, 1, 4, tzinfo=timezone.utc)

    fallback_listing = [
        SimpleNamespace(
            entries=[_make_file(f"{folder}/HealthAutoExport-20240104.json", new_mod)],
            cursor="cursor-refreshed",
            has_more=False,
        )
    ]

    fake_dbx = FakeDropbox(
        fallback_listing,
        incremental_results=[],
        incremental_exception=DropboxException("cursor invalid"),
    )
    client = _build_client(fake_dbx)
    client._folder_cursors[folder] = "stale-cursor"
    client._folder_latest_sync[folder] = previous_sync

    result = client.find_new_export_files(folder, previous_sync)

    assert result == [(new_mod, f"{folder}/HealthAutoExport-20240104.json")]
    assert fake_dbx.continue_calls == 1
    assert fake_dbx.list_calls == 1
    assert client._folder_cursors[folder] == "cursor-refreshed"
    assert client._folder_latest_sync[folder] == new_mod
    """Perform test find new export files falls back on cursor error."""
