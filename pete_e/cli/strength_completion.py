"""Local operator confirmations for exact owned prescriptions."""

from datetime import date
import json
from pathlib import Path

import typer

from pete_e.application.strength_completion import StrengthCompletionService
from pete_e.domain.auth import AuthenticatedPrincipal, PROFILE_MANAGE_ALL_SCOPE

app = typer.Typer(help="Review and record operator-reported strength completion.")


def _principal():
    return AuthenticatedPrincipal.for_machine(
        "strength-completion-cli", auth_scheme="cli", scopes=(PROFILE_MANAGE_ALL_SCOPE,)
    )


@app.command("review")
def review(
    profile_id: int = typer.Option(..., min=1),
    workout_id: int = typer.Option(..., min=1),
    status: str = typer.Option(..., help="completed, not_completed, or unknown"),
    reason: str = typer.Option(...),
    output: Path = typer.Option(
        ..., help="New request JSON file to review before recording."
    ),
    performed_on: str | None = typer.Option(
        None, help="Explicit YYYY-MM-DD, required only for completed."
    ),
):
    request = StrengthCompletionService().review(
        principal=_principal(),
        profile_id=profile_id,
        workout_id=workout_id,
        status=status,
        reason=reason,
        performed_on=date.fromisoformat(performed_on) if performed_on else None,
    )
    # Never overwrite an existing reviewed request or lose its retry identity.
    with output.open("x", encoding="utf-8") as stream:
        json.dump(request, stream, indent=2)
        stream.write("\n")
    typer.echo(
        f"Review {output}. Nothing recorded; submit this exact file with record."
    )


@app.command("record")
def record(request_file: Path):
    request = json.loads(request_file.read_text(encoding="utf-8"))
    identity = StrengthCompletionService().record(request, principal=_principal())
    typer.echo(
        f"Recorded operator report {identity}; retain the file for exact retries."
    )


@app.command("reassess")
def reassess(profile_id: int = typer.Option(..., min=1)):
    result = StrengthCompletionService().reassess(profile_id, principal=_principal())
    typer.echo(json.dumps(result, indent=2))
