"""Trusted local connection management. No remote account writes or public route."""

from datetime import date, datetime
import json
from pathlib import Path
from uuid import UUID

import typer

from pete_e.application.provider_connections import ProviderConnectionService
from pete_e.domain.auth import AuthenticatedPrincipal, PROFILE_MANAGE_ALL_SCOPE


app = typer.Typer(
    help="Bind configured sources, rotate credentials, and disconnect retained identities."
)


def _principal():
    return AuthenticatedPrincipal.for_machine(
        "connection-cli", auth_scheme="cli", scopes=(PROFILE_MANAGE_ALL_SCOPE,)
    )


@app.command("bind-configured")
def bind_configured(
    provider: str,
    profile_id: int = typer.Option(..., "--profile-id"),
    timezone_name: str = typer.Option(..., "--timezone"),
    account_id: str | None = typer.Option(None, "--account-id"),
    installation_id: str | None = typer.Option(None, "--installation-id"),
    legacy_default: bool = typer.Option(
        False,
        "--legacy-default",
        help="Reserve the existing scheduled/CLI source slot permanently.",
    ),
    start_after: str | None = typer.Option(
        None,
        "--start-after",
        help="Dropbox: explicit initial file modification cutoff with UTC offset.",
    ),
):
    """Explicitly copy configured credentials to an immutable profile binding."""
    try:
        binding = ProviderConnectionService().bind_configured(
            principal=_principal(),
            provider=provider,
            profile_id=profile_id,
            timezone_name=timezone_name,
            account_id=account_id,
            installation_id=installation_id,
            legacy_default=legacy_default,
            start_after=datetime.fromisoformat(start_after) if start_after else None,
        )
        typer.echo(
            f"Bound {binding.provider} connection {binding.id} to profile {binding.profile_id}."
        )
    except Exception:
        typer.echo(
            "Binding failed. Check explicit identity, source reservation, profile and credential configuration.",
            err=True,
        )
        raise typer.Exit(1) from None


@app.command("disconnect")
def disconnect(provider: str, connection_id: UUID):
    """Stop execution; retain account/source reservation, credentials and history."""
    service = ProviderConnectionService()
    binding = service.repository.select(provider, connection_id=connection_id)
    service.disconnect(principal=_principal(), binding=binding)
    typer.echo(f"Disconnected {binding.id}; identity and checkpoints retained.")


@app.command("reconnect")
@app.command("rotate")
def rotate(
    provider: str,
    connection_id: UUID,
    credentials_file: Path = typer.Option(..., "--credentials-file"),
):
    """Install protected candidate JSON credentials for the same account/source."""
    try:
        service = ProviderConnectionService()
        binding = service.repository.select(provider, connection_id=connection_id)
        credentials = json.loads(credentials_file.read_text(encoding="utf-8"))
        service.rotate(principal=_principal(), binding=binding, credentials=credentials)
        typer.echo(
            f"Credentials installed for {binding.id}; token values are not displayed."
        )
    except Exception:
        typer.echo(
            "Credential installation failed; connection identity cannot be changed.",
            err=True,
        )
        raise typer.Exit(1) from None


@app.command("ingest")
def ingest(
    provider: str,
    connection_id: UUID,
    days: int = typer.Option(8, min=1),
    start: str | None = typer.Option(None),
    end: str | None = typer.Option(None),
):
    """Run a manually selected source; does not retarget scheduled jobs or delivery."""
    try:
        result = ProviderConnectionService().ingest(
            principal=_principal(),
            provider=provider,
            connection_id=connection_id,
            days=days,
            start_date=date.fromisoformat(start) if start else None,
            end_date=date.fromisoformat(end) if end else None,
        )
    except Exception:
        typer.echo(
            "Source execution failed; check binding, activity and rollout gates.",
            err=True,
        )
        raise typer.Exit(1) from None
    typer.echo(f"Connection {connection_id}: {'ok' if result.success else 'failed'}")
    if not result.success:
        raise typer.Exit(1)


@app.command("wger-export-status")
def wger_export_status(connection_id: UUID, intent_id: UUID):
    """Inspect retained export identity and operation outcomes without provider calls."""
    service = ProviderConnectionService()
    binding = service.repository.select("wger", connection_id=connection_id)
    from pete_e.infrastructure.wger_export_repository import (
        PostgresWgerExportRepository,
    )

    repository = PostgresWgerExportRepository(service.repository.pool)
    intent = repository.get(binding, intent_id)
    typer.echo(
        f"Connection {binding.id}; installation {binding.installation_id}; account {binding.account_id}; server {binding.server_url}"
    )
    typer.echo(
        f"Intent {intent['id']}; plan {intent['plan_id']}; week {intent['week_number']}; phase {intent['phase']}"
    )
    for operation in repository.operations(intent_id):
        response = operation["response"] or {}
        typer.echo(
            f"{operation['operation_key']} {operation['method']} {operation['path']} {operation['state']} resource_id={response.get('id')}"
        )


def _recover_wger_export(connection_id, intent_id, *, abort):
    from pete_e.application.services import WgerExportService
    from pete_e.infrastructure.postgres_dal import PostgresDal
    from pete_e.infrastructure.wger_export_repository import (
        PostgresWgerExportRepository,
    )

    service = ProviderConnectionService()
    binding = service.repository.select("wger", connection_id=connection_id)
    repository = PostgresWgerExportRepository(service.repository.pool)
    intent = repository.get(binding, intent_id)
    client = service.client(
        "wger", connection_id=connection_id, profile_id=intent["profile_id"]
    )
    exporter = WgerExportService(
        PostgresDal(service.repository.pool), client, export_repository=repository
    )
    target = dict(
        plan_id=intent["plan_id"],
        week_number=intent["week_number"],
        start_date=intent["week_start"],
    )
    if abort:
        exporter.abort_staged_export(**target, intent_id=intent_id)
        typer.echo(
            f"Aborted staging for {intent_id}; retained history and unrelated resources."
        )
    else:
        result = exporter.replace_stored_plan_week(
            **target, request_key=intent["request_key"]
        )
        typer.echo(
            f"Export {intent_id}: routine {result['routine_id']} on connection {binding.id}."
        )


@app.command("wger-export-retry")
def wger_export_retry(connection_id: UUID, intent_id: UUID):
    """Resume the recorded payload on its exact connection, subject to lifecycle gates."""
    _recover_wger_export(connection_id, intent_id, abort=False)


@app.command("wger-export-abort")
def wger_export_abort(connection_id: UUID, intent_id: UUID):
    """Delete an acknowledged unpublished staging tree; refuse unknown root creates."""
    _recover_wger_export(connection_id, intent_id, abort=True)
