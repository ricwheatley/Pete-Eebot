"""Public service authority and single-attempt mutation transport contracts."""

from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import pytest
import requests
from typer.testing import CliRunner

from pete_e.application.services import WgerExportService
from pete_e.domain.provider_connection import ConnectionUnavailable
from pete_e.infrastructure.wger_client import WgerClient, WgerError


@pytest.mark.parametrize("owner", [None, {"profile_id": None}])
@pytest.mark.parametrize("replacement", [False, True])
def test_null_or_missing_plan_never_selects_credentials_or_runs_readiness(
    owner, replacement
):
    dal = SimpleNamespace(get_plan_owner=lambda _: owner)
    factory = Mock(side_effect=AssertionError("must not select credentials"))
    validation = Mock()
    service = WgerExportService(
        dal, client_factory=factory, validation_service=validation
    )
    method = (
        service.replace_stored_plan_week if replacement else service.export_plan_week
    )
    with pytest.raises(ConnectionUnavailable, match="owned plan"):
        method(plan_id=12, week_number=1, start_date=date(2026, 9, 7))
    factory.assert_not_called()
    assert not validation.mock_calls


def test_unbound_client_cannot_execute_or_use_legacy_export_history():
    dal = SimpleNamespace(
        get_plan_owner=lambda _: {"profile_id": 1},
        was_week_exported=Mock(
            side_effect=AssertionError("historical log is not authority")
        ),
    )
    client = Mock(binding=None)
    service = WgerExportService(dal, client, validation_service=Mock())
    with pytest.raises(ConnectionUnavailable, match="owner"):
        service.export_plan_week(12, 1, date(2026, 9, 7), force_overwrite=True)
    assert not client.mock_calls


@pytest.mark.parametrize("method", ["POST", "PATCH", "DELETE"])
@pytest.mark.parametrize("failure", ["timeout", "503"])
def test_mutation_transport_never_retries_a_lost_or_failed_response(
    monkeypatch, method, failure
):
    client = WgerClient()
    client.max_retries = 3
    client.backoff_base = 0
    if failure == "timeout":
        send = Mock(side_effect=requests.Timeout("synthetic lost response"))
    else:
        response = requests.Response()
        response.status_code = 503
        send = Mock(return_value=response)
    monkeypatch.setattr(requests, "request", send)
    with pytest.raises(WgerError):
        client._request(method, "/routine/" if method == "POST" else "/routine/12/")
    assert send.call_count == 1


@pytest.mark.parametrize(
    "command", ["wger-export-status", "wger-export-retry", "wger-export-abort"]
)
def test_recovery_cli_carries_exact_connection_intent_and_recorded_target(
    monkeypatch, command
):
    from pete_e.cli import connections
    from pete_e.application import services
    from pete_e.infrastructure import wger_export_repository, postgres_dal

    connection_id = UUID("00000000-0000-4000-8000-000000000001")
    intent_id = UUID("00000000-0000-4000-8000-000000000002")
    source = SimpleNamespace(
        id=connection_id,
        installation_id=UUID("00000000-0000-4000-8000-000000000003"),
        server_url="https://synthetic.example/api/v2",
        account_id="42",
    )
    provider = Mock()
    provider.repository.select.return_value = source
    repository = Mock()
    repository.get.return_value = {
        "id": intent_id,
        "profile_id": 9,
        "plan_id": 17,
        "week_number": 2,
        "week_start": date(2026, 9, 7),
        "request_key": "frozen",
        "phase": "building",
    }
    repository.operations.return_value = [
        {
            "operation_key": "build:000001",
            "method": "POST",
            "path": "/routine/",
            "state": "pending",
            "response": None,
        }
    ]
    exporter = Mock()
    exporter.replace_stored_plan_week.return_value = {"routine_id": 31}
    monkeypatch.setattr(connections, "ProviderConnectionService", lambda: provider)
    monkeypatch.setattr(
        wger_export_repository, "PostgresWgerExportRepository", lambda _: repository
    )
    monkeypatch.setattr(postgres_dal, "PostgresDal", lambda _: object())
    monkeypatch.setattr(services, "WgerExportService", lambda *a, **kw: exporter)
    result = CliRunner().invoke(
        connections.app, [command, str(connection_id), str(intent_id)]
    )
    assert result.exit_code == 0, result.output
    provider.repository.select.assert_called_once_with(
        "wger", connection_id=connection_id
    )
    repository.get.assert_called_once_with(source, intent_id)
    if command == "wger-export-status":
        provider.client.assert_not_called()
        assert "pending" in result.output and str(connection_id) in result.output
    else:
        provider.client.assert_called_once_with(
            "wger", connection_id=connection_id, profile_id=9
        )
        target = dict(plan_id=17, week_number=2, start_date=date(2026, 9, 7))
        if command == "wger-export-retry":
            exporter.replace_stored_plan_week.assert_called_once_with(
                **target, request_key="frozen"
            )
        else:
            exporter.abort_staged_export.assert_called_once_with(
                **target, intent_id=intent_id
            )
