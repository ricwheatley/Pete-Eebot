from datetime import date
import json
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from pete_e.application.strength_completion import StrengthCompletionService
from pete_e.cli import strength_completion as cli
from pete_e.domain.auth import AuthenticatedPrincipal, PROFILE_MANAGE_ALL_SCOPE


@pytest.mark.parametrize(
    "principal", [None, AuthenticatedPrincipal.for_machine("reader", auth_scheme="cli")]
)
def test_report_and_reassessment_authorize_before_repository_access(principal):
    def forbidden(*args, **kwargs):
        pytest.fail("unauthorized repository call")

    service = StrengthCompletionService(
        SimpleNamespace(review=forbidden, record=forbidden, difficulty=forbidden)
    )
    for call in [
        lambda: service.review(principal=principal),
        lambda: service.record({}, principal=principal),
        lambda: service.reassess(41, principal=principal),
    ]:
        with pytest.raises(PermissionError):
            call()


def test_local_cli_preserves_reviewed_identity_actor_and_explicit_profile(
    monkeypatch, tmp_path
):
    calls = []
    request = dict(id="00000000-0000-4000-8000-000000000001", profile_id=41)
    repo = SimpleNamespace(
        review=lambda **kw: calls.append(("review", kw)) or request,
        record=lambda payload, **kw: calls.append(("record", payload, kw))
        or payload["id"],
        difficulty=lambda owner, **kw: calls.append(("difficulty", owner, kw))
        or {"current_cap": 2},
    )
    monkeypatch.setattr(
        cli, "StrengthCompletionService", lambda: StrengthCompletionService(repo)
    )
    runner, path = CliRunner(), tmp_path / "review.json"
    args = [
        "review",
        "--profile-id",
        "41",
        "--workout-id",
        "7",
        "--status",
        "completed",
        "--performed-on",
        "2026-05-04",
        "--reason",
        "Reviewed with athlete",
        "--output",
        str(path),
    ]
    assert runner.invoke(cli.app, args).exit_code == 0
    assert json.loads(path.read_text()) == request
    assert not any(c[0] == "record" for c in calls)
    assert calls[0][1]["performed_on"] == date(2026, 5, 4)
    assert runner.invoke(cli.app, args).exit_code != 0
    assert runner.invoke(cli.app, ["record", str(path)]).exit_code == 0
    assert calls[-1] == (
        "record",
        request,
        {"actor": "machine:strength-completion-cli"},
    )
    assert runner.invoke(cli.app, ["reassess", "--profile-id", "41"]).exit_code == 0
    assert calls[-1] == ("difficulty", 41, {"reassess": True})


def test_service_records_authenticated_actor_instead_of_request_metadata():
    principal = AuthenticatedPrincipal.for_machine(
        "operator", auth_scheme="cli", scopes=(PROFILE_MANAGE_ALL_SCOPE,)
    )
    seen = []
    service = StrengthCompletionService(
        SimpleNamespace(record=lambda request, **kw: seen.append(kw))
    )
    service.record({}, principal=principal)
    assert seen == [{"actor": "machine:operator"}]
