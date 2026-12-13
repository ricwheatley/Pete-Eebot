import importlib
from unittest import mock

import pytest


@pytest.fixture()
def generate_plan_module():
    module = importlib.import_module("scripts.generate_plan")
    return module
    """Perform generate plan module."""


def test_generate_plan_cli_invokes_service(monkeypatch, generate_plan_module):
    saved = mock.Mock(id="request", profile_id=41)
    prepare = mock.Mock(return_value=saved)
    execute = mock.Mock()
    monkeypatch.setattr(generate_plan_module, "prepare_command", prepare)
    monkeypatch.setattr(generate_plan_module, "run_target", execute)
    monkeypatch.setattr("sys.argv", ["generate_plan", "--start-date", "2025-10-27", "--dry-run"])

    generate_plan_module.main()

    assert prepare.call_args.kwargs["parameters"] == {"start_date":"2025-10-27","dry_run":True}
    execute.assert_called_once_with(saved)
    """Perform test generate plan cli invokes service."""
