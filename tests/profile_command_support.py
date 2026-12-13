"""Replace only the new command persistence port in older presentation contracts.

These fixtures have no profile assignments: owners/machines target synthetic 41;
operators are unassigned. Real authority/leases/CLI routing are proved separately.
"""

from datetime import date
from uuid import uuid4

import pytest

from pete_e.application.exceptions import NotFoundError
from pete_e.domain.command_target import CommandTarget


@pytest.fixture(autouse=True)
def isolated_command_targets(monkeypatch):
    from pete_e.api_routes import dependencies, plan, status_sync
    from pete_e.cli import profile_jobs

    def prepare(request, operation, parameters, payload=None):
        principal = request.state.auth_principal
        if principal.user and not principal.is_owner:
            raise NotFoundError("Profile not found", code="profile_not_found")
        target = CommandTarget(
            str(uuid4()),
            41,
            principal.audit_fields(),
            operation,
            parameters,
            "Europe/London",
            date(2026, 5, 18),
            {},
            (),
        )
        request.state.command_target = target
        return target

    monkeypatch.setattr(dependencies, "prepare_profile_command", prepare)
    monkeypatch.setattr(plan, "prepare_profile_command", prepare)
    monkeypatch.setattr(status_sync, "prepare_profile_command", prepare)
    monkeypatch.setattr(profile_jobs, "report_target", lambda target: None)
    # Existing CLI algorithm/presentation contracts replace the command gateway.
    # This is not target execution evidence; the new PG/CLI suite runs it for real.
    monkeypatch.setattr(
        profile_jobs,
        "prepare_command",
        lambda **kw: CommandTarget(
            str(uuid4()),
            41,
            kw["principal"].audit_fields(),
            kw["operation"],
            kw["parameters"],
            "Europe/London",
            date(2026, 5, 18),
            {},
            (),
        ),
    )
    monkeypatch.setattr(
        profile_jobs,
        "run_target",
        lambda target, callback=None, **kw: callback() if callback else None,
    )
