"""Offline contracts for identity, authority, credentials, and actual client selection."""

from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone
import json
from types import SimpleNamespace
from uuid import uuid4

import dropbox
import pytest
from click import unstyle
from typer.testing import CliRunner

from pete_e.application.provider_connections import ProviderConnectionService
from pete_e.application.services import WgerExportService
from pete_e.cli.connections import app
from pete_e.domain.auth import AuthenticatedPrincipal
from pete_e.domain.provider_connection import ConnectionUnavailable, ProviderConnection
from pete_e.domain.profile import UserProfile
from pete_e.domain.daily_sync import DailySyncService
from pete_e.infrastructure.apple_dropbox_client import AppleDropboxClient
from pete_e.infrastructure.connection_credentials import (
    ConnectionAccess,
    ConnectionCredentials,
)


def source(provider="withings", **kwargs):
    extra = {}
    if provider == "dropbox":
        extra = dict(
            namespace_id="root-a",
            health_folder="/health",
            workouts_folder="/workouts",
            health_folder_id="id:health",
            workouts_folder_id="id:workouts",
            source_start_at="2026-09-01T00:00:00+00:00",
        )
    if provider == "wger":
        extra = dict(installation_id=uuid4(), server_url="https://wger.example/api/v2")
    return ProviderConnection(
        uuid4(),
        1,
        provider,
        "123",
        "Europe/London",
        legacy_default=True,
        **extra,
        **kwargs,
    )


class Repository:
    def __init__(self, binding):
        self.binding = binding
        self.enabled = True
        self.leases = 0

    def select(self, provider, *, profile_id=None, connection_id=None):
        assert provider == self.binding.provider
        assert profile_id in (None, self.binding.profile_id)
        assert connection_id in (None, self.binding.id)
        return self.binding

    @contextmanager
    def lease(self, binding):
        assert binding == self.binding
        if not self.enabled:
            raise ConnectionUnavailable("Disconnected")
        self.leases += 1
        yield


@pytest.mark.parametrize(
    "principal",
    [
        None,
        AuthenticatedPrincipal.for_machine(
            "reader", auth_scheme="cli", scopes=("profiles:read:any",)
        ),
    ],
)
def test_management_denied_before_identity_discovery_or_repository(principal):
    service = ProviderConnectionService(repository=object(), credentials=object())
    for invoke in (
        lambda: service.bind_configured(
            principal=principal, provider="dropbox", profile_id=1, timezone_name="UTC"
        ),
        lambda: service.rotate(principal=principal, binding=source(), credentials={}),
        lambda: service.disconnect(principal=principal, binding=source()),
    ):
        with pytest.raises(PermissionError):
            invoke()


def test_files_reject_swapped_identity_corruption_and_missing_without_secret_disclosure(
    tmp_path,
):
    store = ConnectionCredentials(tmp_path)
    a = source()
    b = replace(a, id=uuid4(), profile_id=2, account_id="456")
    store.write(a, {"refresh_token": "secret-a"})
    store.write(b, {"refresh_token": "secret-b"})
    assert store.read(a)["refresh_token"] == "secret-a"
    path = tmp_path / f"{a.id}.json"
    path.write_bytes((tmp_path / f"{b.id}.json").read_bytes())
    with pytest.raises(ConnectionUnavailable):
        store.read(a)
    path.write_text("secret-invalid-json", encoding="utf-8")
    with pytest.raises(ConnectionUnavailable) as exc:
        store.read(a)
    assert "secret" not in str(exc.value)
    path.unlink()
    with pytest.raises(ConnectionUnavailable):
        store.read(a)
    assert store.read(b)["refresh_token"] == "secret-b"


def test_scoped_wger_never_uses_global_key_and_refuses_wrong_plan_owner(
    tmp_path, monkeypatch
):
    binding = source("wger")
    store = ConnectionCredentials(tmp_path)
    repo = Repository(binding)
    service = ProviderConnectionService(repo, store)
    credentials = dict(
        account_id=binding.account_id,
        installation_id=str(binding.installation_id),
        server_url=binding.server_url,
    )
    store.write(binding, credentials)
    client = service.client("wger", profile_id=1)
    with pytest.raises(ConnectionUnavailable):
        client._headers()
    store.write(binding, {**credentials, "api_key": "scoped-key"})
    assert client._headers()["Authorization"] == "Token scoped-key"
    export = WgerExportService(
        SimpleNamespace(get_plan_owner=lambda _: {"profile_id": 2}),
        client,
        validation_service=object(),
    )
    for operation in (export.export_plan_week, export.replace_stored_plan_week):
        with pytest.raises(ConnectionUnavailable, match="Plan owner"):
            operation(plan_id=99, week_number=1, start_date=datetime(2026, 9, 7).date())
    repo.enabled = False
    with pytest.raises(ConnectionUnavailable):
        client._headers()


def test_dropbox_scoped_replay_uses_committed_checkpoint_and_pinned_folders(tmp_path):
    binding = source("dropbox")
    repo = Repository(binding)
    store = ConnectionCredentials(tmp_path)
    creds = {"app_key": "test", "app_secret": "test", "refresh_token": "test"}
    store.write(binding, creds)
    access = ConnectionAccess(binding, repo, store)
    client = AppleDropboxClient.__new__(AppleDropboxClient)
    client.binding = binding
    client._connection_access = access
    client._credentials = creds
    client._folder_cursors = {"/health": "uncommitted-cursor"}
    since = datetime(2026, 9, 1, tzinfo=timezone.utc)
    client._folder_latest_sync = {"/health": since}
    calls = []
    folder_id = {"/health": "id:health", "/workouts": "id:workouts"}
    client.dbx = SimpleNamespace(
        files_get_metadata=lambda path: dropbox.files.FolderMetadata(
            name=path[1:], id=folder_id[path]
        ),
        files_list_folder=lambda *args, **kwargs: calls.append(args)
        or dropbox.files.ListFolderResult(entries=[], cursor="next", has_more=False),
        files_list_folder_continue=lambda *args: pytest.fail(
            "speculative cursor skipped retry"
        ),
    )
    assert client.find_new_export_files("/health", since) == []
    assert client.find_new_export_files("/health", since) == []
    assert calls == [("/health",), ("/health",)]
    with pytest.raises(ConnectionUnavailable):
        client.find_new_export_files("/unrelated", since)
    with pytest.raises(ConnectionUnavailable):
        client.download_as_bytes("/unrelated/HealthAutoExport.json")
    folder_id["/health"] = "id:replacement"
    with pytest.raises(ConnectionUnavailable, match="folder changed"):
        client.find_new_export_files("/health", since)


def test_cli_binding_requires_explicit_profile_and_timezone_and_hides_candidate_secrets(
    tmp_path,
):
    runner = CliRunner()
    result = runner.invoke(app, ["bind-configured", "withings"])
    assert result.exit_code == 2
    assert "profile-id" in unstyle(result.output)
    assert runner.invoke(app, ["--help"]).exit_code == 0
    # Candidate parsing errors must not echo secret data or the JSON document.
    candidate = tmp_path / "candidate.json"
    candidate.write_text(
        json.dumps({"refresh_token": "do-not-display"}), encoding="utf-8"
    )
    # Invalid UUID is rejected by the framework before any repository/provider call.
    result = runner.invoke(
        app,
        ["rotate", "withings", "invalid-uuid", "--credentials-file", str(candidate)],
    )
    assert result.exit_code == 2
    assert "do-not-display" not in result.output


def test_withings_rejects_supplied_other_or_null_owner_before_fetch_or_write(tmp_path):
    binding = source()
    access = ConnectionAccess(
        binding, Repository(binding), ConnectionCredentials(tmp_path)
    )
    service = DailySyncService(
        repository=object(),
        withings_source=SimpleNamespace(binding=binding, _connection_access=access),
        apple_ingestor=None,
        wger_ingestor=None,
        profile_service=object(),
    )
    for owner in (2, None):
        result = service._sync_withings(
            days=1, profile=UserProfile(owner, "other", "Other")
        )
        assert not result.success
        assert result.statuses == {"Withings": "failed"}


def test_manual_ingest_cli_carries_exact_connection_id_and_principal(monkeypatch):
    from pete_e.cli import connections

    calls = []

    class Service:
        def ingest(self, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(success=True)

    monkeypatch.setattr(connections, "ProviderConnectionService", Service)
    connection_id = uuid4()
    result = CliRunner().invoke(
        app, ["ingest", "withings", str(connection_id), "--days", "2"]
    )
    assert result.exit_code == 0
    assert calls[0]["connection_id"] == connection_id
    assert calls[0]["principal"].can_manage_profiles
    assert calls[0]["days"] == 2


def test_atomic_credential_replace_failure_retains_previous_tokens(
    tmp_path, monkeypatch
):
    store = ConnectionCredentials(tmp_path)
    binding = source()
    store.write(binding, {"refresh_token": "before"})

    def fail(*args):
        raise OSError("disk replacement failed with secret-candidate")

    monkeypatch.setattr("pete_e.infrastructure.connection_credentials.os.replace", fail)
    with pytest.raises(ConnectionUnavailable) as error:
        store.write(binding, {"refresh_token": "candidate"})
    assert "secret-candidate" not in str(error.value)
    assert store.read(binding) == {"refresh_token": "before"}
    assert list(tmp_path.iterdir()) == [tmp_path / f"{binding.id}.json"]


def test_scoped_withings_expiry_keeps_reauthorization_alert_without_provider_secrets(
    tmp_path, monkeypatch
):
    binding = source()
    store = ConnectionCredentials(tmp_path)
    store.write(
        binding,
        dict(
            userid="123",
            client_id="test",
            client_secret="test-secret",
            access_token="test-access",
            refresh_token="test-refresh",
            expires_at=1,
        ),
    )
    client = ProviderConnectionService(Repository(binding), store).client("withings")
    monkeypatch.setattr(
        "pete_e.infrastructure.withings_client.requests.post",
        lambda *args, **kwargs: SimpleNamespace(
            status_code=400,
            json=lambda: {"status": 101, "error": "secret-provider-error"},
        ),
    )
    with pytest.raises(ConnectionUnavailable, match="authentication expired") as error:
        client.ensure_fresh_token()
    assert "secret-provider-error" not in str(error.value)
    assert client.get_token_state().requires_reauth
