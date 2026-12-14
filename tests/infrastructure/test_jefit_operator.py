"""No real network or credentials. Test the Linux trial console in isolation."""

from datetime import timedelta
import os
import signal
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from pete_e.cli import jefit_trial as cli
from pete_e.domain.command_target import target_scope
from pete_e.domain.jefit_import import bounds
from pete_e.domain.provider_connection import ConnectionUnavailable
from pete_e.infrastructure.jefit_connection import _sessions_request
from pete_e.infrastructure import jefit_https
from pete_e.infrastructure.jefit_operator import OperatorSession
from pete_e.infrastructure.jefit_trial import OPERATION, TrialApproval
from tests.infrastructure.test_jefit_trial import terms


pytestmark = pytest.mark.contract


def test_no_ambient_settings():
    subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; import pete_e.cli.jefit_trial; assert 'pete_e.config' not in sys.modules",
        ],
        check=True,
        env={"PATH": os.environ["PATH"]},
    )


def test_reject_invalid_controls():
    assert cli._controls("1/3 1/3 2/4") == {(1, 3): 2, (2, 4): 1}
    for raw in ("", "0/0", "2/1", "workout", "2/3 4/-1"):
        with pytest.raises(ValueError):
            cli._controls(raw)


def test_isolated_setup(monkeypatch, tmp_path):
    root = tmp_path / "trial"
    monkeypatch.setattr(cli, "ROOT", root)
    fake = MagicMock(side_effect=["a" * 64, "a" * 64, "127.0.0.1:12345"])
    monkeypatch.setattr(cli, "_docker", fake)
    db = MagicMock()
    db.return_value.__enter__.return_value.execute.return_value.fetchone.return_value = (
        cli.DB,
        cli.DB,
    )
    monkeypatch.setattr(cli.psycopg, "connect", db)
    apply = MagicMock()
    monkeypatch.setattr(cli, "upgrade_database", apply)
    previous = os.umask(0o077)
    try:
        cli._prepare()
    finally:
        os.umask(previous)
    assert (root / "ready").exists()
    assert "127.0.0.1::5432" in fake.call_args_list[0].args
    assert "host=127.0.0.1" in apply.call_args.args[0]
    assert "dbname=pete_j06l" in apply.call_args.args[0]
    with pytest.raises(FileExistsError):
        cli._prepare()
    fake.side_effect = ["b" * 64]
    with pytest.raises(ValueError):
        cli._database()
    fake.side_effect = ["a" * 64, "0.0.0.0:12345"]
    with pytest.raises(ValueError):
        cli._database()
    (root / "db-key").chmod(0o644)
    with pytest.raises(PermissionError):
        cli._database()


def test_scope_and_reservation_required(monkeypatch):
    g = terms()
    a = TrialApproval(g, "actor", "701", True, True, True, False)
    binding = SimpleNamespace(
        id=g.connection_id, provider="jefit", account_id="701", connected=False
    )
    pool = MagicMock()
    pool.connection.return_value.__enter__.return_value.execute.return_value.fetchone.return_value = None
    session = OperatorSession(pool, a, "synthetic", (), lambda: False)
    assert session.attest("different", g.credential_version) is None
    assert session.attest("synthetic", uuid4()) is None
    lo, hi = bounds(g.first, g.first, g.zone)
    request = _sessions_request(
        binding,
        session.read(binding),
        lambda pat: session.attest(pat, g.credential_version),
        dict(startDate=int(lo), endDate=int(hi)),
    )
    factory = MagicMock()
    monkeypatch.setattr(jefit_https, "HTTPSConnection", factory)
    with pytest.raises(ConnectionUnavailable):
        jefit_https.protected_get(request)
    with pytest.raises(ConnectionUnavailable):
        session.send(request, allow_redirects=False, deadline=0)
    monkeypatch.setattr(signal, "getitimer", lambda _: (1, 0))
    monkeypatch.setattr(signal, "getsignal", lambda _: signal.SIG_DFL)
    target = SimpleNamespace(
        operation=OPERATION,
        id=str(g.request_id),
        parameters=g.parameters(),
        profile_id=g.profile_id,
        connections={"jefit": str(binding.id)},
        actor={"actor_id": "actor"},
    )
    with target_scope(target):
        with pytest.raises(ConnectionUnavailable, match="reservation"):
            session.send(request, allow_redirects=False, deadline=0)
        request.url += "&page=2"
        with pytest.raises(ConnectionUnavailable):
            session.send(request, allow_redirects=False, deadline=0)
    session.close()
    with pytest.raises(ConnectionUnavailable):
        session.read(binding)
    factory.assert_not_called()


def test_no_live_read_without_confirmed_dates_and_pat(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    factory = MagicMock()
    monkeypatch.setattr(jefit_https, "HTTPSConnection", factory)
    pool = MagicMock()
    query = pool.connection.return_value.__enter__.return_value.execute.return_value
    query.fetchone.side_effect = [None, (1,), None, (1,)]
    today = cli.datetime.now(cli.ZoneInfo(cli.ZONE)).date()
    replies = iter([str(today - timedelta(days=1)), "2025-03-30", "NO"])
    monkeypatch.setattr("builtins.input", lambda _: next(replies))
    private = iter(["701", "1/1", "1/1", "synthetic"])
    monkeypatch.setattr(cli, "getpass", lambda _: next(private))
    with pytest.raises(ValueError):
        cli._run(pool)
    with pytest.raises(PermissionError):
        cli._run(pool)
    assert not list(tmp_path.iterdir())
    factory.assert_not_called()
