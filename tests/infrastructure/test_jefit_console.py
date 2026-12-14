"""J06B private console contracts. No production paths, credentials or sockets."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4
import os

import pytest

from pete_e.cli import jefit_operations as cli
from pete_e.domain.auth import AuthUser
from pete_e.domain.provider_connection import ConnectionUnavailable
from pete_e.infrastructure import jefit_operations as ops
from pete_e.infrastructure.jefit_readiness import VerifiedCredentials

pytestmark = pytest.mark.contract


def test_independent_file_requires_exact_token_and_safe_permissions(
    monkeypatch, tmp_path
):
    pytest.importorskip("resource")
    from pete_e.cli import jefit_attest as issuer

    directory = tmp_path / "proofs"
    directory.mkdir(mode=0o750)
    monkeypatch.setattr(ops, "PROOFS", directory)
    lstat = Path.lstat
    fstat = os.fstat

    def metadata(info):
        return SimpleNamespace(
            st_uid=0, st_gid=info.st_gid, st_mode=info.st_mode, st_size=info.st_size
        )

    # Simulate separate root ownership. No real ownership changes.
    monkeypatch.setattr(Path, "lstat", lambda path: metadata(lstat(path)))
    expiry = datetime.now(timezone.utc) + timedelta(minutes=20)
    with monkeypatch.context() as patched:
        patched.setattr(os, "fchown", Mock())
        version = issuer.issue(directory, "opaque-synthetic", "701", expiry)
        with pytest.raises(FileExistsError):
            issuer.issue(directory, "opaque-synthetic", "701", expiry)
    path = ops.proof_path("opaque-synthetic")
    assert "opaque-synthetic" not in path.read_text()
    creds = VerifiedCredentials(tmp_path, ops.verify_token, "701", version)
    with monkeypatch.context() as patched:
        patched.setattr(os, "fstat", lambda fd: metadata(fstat(fd)))
        assert creds.attest("opaque-synthetic") == ("701", "read-only")
        with pytest.raises(ConnectionUnavailable):
            creds.attest("different")
        path.chmod(0o660)
        with pytest.raises(ConnectionUnavailable):
            creds.attest("opaque-synthetic")
        path.unlink()
        with pytest.raises(ConnectionUnavailable):
            creds.attest("opaque-synthetic")


@pytest.mark.parametrize(
    "role,mfa", [("operator", True), ("owner", False), ("owner", True)]
)
def test_private_authentication(monkeypatch, role, mfa):
    users = Mock()
    users.authenticate_user.return_value = AuthUser(
        10, "synthetic", None, None, (role,), True
    )
    users.user_requires_mfa.return_value = True
    users.verify_mfa_code.return_value = mfa
    monkeypatch.setattr(cli, "getpass", lambda prompt: "synthetic")
    if role == "owner" and mfa:
        assert cli.owner(users).can_manage_profiles
    else:
        with pytest.raises(ConnectionUnavailable):
            cli.owner(users)


def test_staging_never_implicitly_activates(monkeypatch, capsys):
    api = Mock()
    api.stage.return_value.id = uuid4()
    answers = iter(["1", "Europe/London", str(uuid4())])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    monkeypatch.setattr(cli, "getpass", Mock(side_effect=["701", "private-synthetic"]))
    cli.run("stage", api, Mock())
    api.stage.assert_called_once()
    api.authorize_reads.assert_not_called()
    api.capture.assert_not_called()
    assert "private-synthetic" not in capsys.readouterr().out


def test_authorization_and_capture_are_distinct(monkeypatch):
    api = Mock()
    actor = Mock()
    source = str(uuid4())
    version = str(uuid4())
    common = ["1", source, "Europe/London", "2026-10-01", "2026-10-02", "2"]
    limits = [
        version,
        "3",
        "3600",
        "2027-01-03T00:00:00+00:00",
        "EXTERNAL READERS COORDINATED",
    ]
    answers = iter(common + limits + ["no"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    with pytest.raises(ConnectionUnavailable):
        cli.run("authorize-reads", api, actor)
    api.authorize_reads.assert_not_called()
    answers = iter(common + limits + ["AUTHORIZE PRODUCTION READS ONLY"])
    cli.run("authorize-reads", api, actor)
    assert api.authorize_reads.call_args.args[1].cap == 3
    api.capture.assert_not_called()
    request = uuid4()
    answers = iter(common + [str(uuid4()), str(request), "ONE READ"])
    cli.run("capture", api, actor)
    assert api.capture.call_args.kwargs["request_id"] == request


def test_wrong_transport_context(monkeypatch):
    wire = Mock()
    monkeypatch.setattr(ops.jefit_https, "_exchange", wire)
    with pytest.raises(ConnectionUnavailable):
        ops.JefitOperations(Mock())._exchange(Mock(), allow_redirects=False)
    wire.assert_not_called()
