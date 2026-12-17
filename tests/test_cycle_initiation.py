"""CLI retirement must precede command preparation, including saved retries."""

from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from pete_e.cli import messenger, profile_jobs


@pytest.mark.parametrize(
    "args",
    [
        ["lets-begin"],
        ["lets-begin", "--start-date", "2024-05-06"],
        ["plan", "--weeks", "4"],
        ["profile-jobs", "scheduled", "sunday_review"],
    ],
)
def test_obsolete_commands_do_not_open_a_repository(monkeypatch, args):
    def unexpected(*args, **kwargs):
        pytest.fail("Retired request reached a live command")

    monkeypatch.setattr(profile_jobs, "CommandTargetRepository", unexpected)
    monkeypatch.setattr(profile_jobs, "prepare_command", unexpected)
    monkeypatch.setattr(messenger, "_build_orchestrator", unexpected)
    result = CliRunner().invoke(messenger.app, args)
    assert result.exit_code == 2 and "retired" in result.output


@pytest.mark.parametrize(
    "operation", ["plan", "lets-begin", "generate_plan", "sunday_review"]
)
def test_saved_cli_retry_cannot_redirect_to_programming(monkeypatch, operation):
    saved = SimpleNamespace(
        operation=operation, parameters={"cli_arguments": [operation]}
    )
    monkeypatch.setattr(
        profile_jobs,
        "CommandTargetRepository",
        lambda: SimpleNamespace(get=lambda _: saved),
    )
    monkeypatch.setattr(
        profile_jobs, "run_target", lambda *_a, **_kw: pytest.fail("dispatched")
    )
    result = CliRunner().invoke(messenger.app, ["profile-jobs", "retry", "synthetic"])
    assert result.exit_code == 2 and "retired" in result.output
