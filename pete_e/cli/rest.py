"""Explicit local operator workflow. No provider access."""

import json
from pathlib import Path

import typer

from pete_e.domain.auth import AuthenticatedPrincipal, PROFILE_MANAGE_ALL_SCOPE
from pete_e.infrastructure.rest_repository import read_policy, update_policy
from pete_e.infrastructure.postgres_dal import get_pool

app = typer.Typer(help="Review and replace a profile's rest.")


def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate rest key")
    return result


@app.command()
def show(profile_id: int = typer.Option(..., min=1)):
    with get_pool().connection() as conn:
        revision, groups, overrides = read_policy(conn, profile_id)
    typer.echo(
        json.dumps(
            dict(
                profile_id=profile_id,
                expected_revision=revision,
                groups=groups,
                overrides=overrides,
            ),
            indent=2,
        )
    )


@app.command()
def replace(request: Path):
    data = json.loads(
        request.read_text(encoding="utf-8"), object_pairs_hook=unique_object
    )
    principal = AuthenticatedPrincipal.for_machine(
        "rest-cli", auth_scheme="cli", scopes=(PROFILE_MANAGE_ALL_SCOPE,)
    )
    revision = update_policy(get_pool(), principal=principal, **data)
    typer.echo(f"Rest revision {revision}")
