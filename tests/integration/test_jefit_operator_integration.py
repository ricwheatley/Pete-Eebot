"""End-to-end operator path on the guarded server. Never open a network connection."""

from datetime import date
from unittest.mock import MagicMock
import json

import pytest

from pete_e.cli import jefit_trial as cli
from pete_e.domain.jefit_import import bounds
from pete_e.infrastructure import jefit_https
from tests.integration.test_jefit_trial_integration import identity
from tests.infrastructure.test_jefit_verification import save

runtime = identity.runtime
pytestmark = pytest.mark.integration


def payload(index):
    data = save(offset=index)
    day = date(2025, 3, 30 + index)
    stamp = int(bounds(day, day, cli.ZONE)[0]) + 3600
    data.update(date=stamp, edit_time=stamp + 10)
    data["logs"][0].update(date=stamp, user_id=data["user_id"])
    for item in data["logs"][0]["log_sets"]:
        item.update(date=stamp, user_id=data["user_id"])
    return data


@pytest.mark.parametrize(
    "mode,expected,calls",
    [
        ("ok", "agreed", 3),
        ("empty", "unexpected", 1),
        ("drift", "disagreed", 1),
        ("revoked", "unexpected", 1),
        ("throttle", "throttled", 1),
        ("timeout", "uncertain", 1),
        ("owner", "unexpected", 1),
        ("foreign_set", "unexpected", 1),
    ],
)
def test_console(runtime, tmp_path, monkeypatch, capsys, mode, expected, calls):
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    replies = iter(["2025-03-30", "APPROVE THREE GETS"])
    private = iter(
        ["701", "1/3" if mode == "drift" else "1/2", "1/2", "synthetic-only"]
    )
    monkeypatch.setattr("builtins.input", lambda _: next(replies))
    monkeypatch.setattr(cli, "getpass", lambda _: next(private))
    factory = MagicMock()
    monkeypatch.setattr(jefit_https, "HTTPSConnection", factory)
    seen = []

    def connection(host, timeout):
        assert host == "www.jefit.com" and timeout == 5
        mock = MagicMock()
        response = mock.getresponse.return_value.__enter__.return_value

        def send(method, path, headers):
            assert method == "GET" and headers == {
                "Authorization": "Bearer synthetic-only"
            }
            pairs = ((30, 30), (31, 31), (30, 31))
            a, b = pairs[len(seen)]
            lower, upper = bounds(date(2025, 3, a), date(2025, 3, b), cli.ZONE)
            assert (
                path
                == f"/api/v2/user/sessions?startDate={int(lower)}&endDate={int(upper)}"
            )
            seen.append(path)
            if mode == "revoked":
                (tmp_path / "revoked").touch()
            if mode == "timeout":
                raise TimeoutError("synthetic-only")

        mock.request.side_effect = send
        response.status = 429 if mode == "throttle" else 200
        response.getheaders.return_value = [
            ("Content-Type", "application/json"),
            ("Retry-After", "90"),
        ]
        rows = [[payload(0)], [payload(1)], [payload(0), payload(1)]][len(seen)]
        if mode == "empty":
            rows = []
        if mode == "owner":
            rows[0]["user_id"] = 702
        if mode == "foreign_set":
            rows[0]["logs"][0]["log_sets"][-1]["user_id"] = 702
        response.read1.side_effect = [json.dumps({"data": rows}).encode(), b""]
        return mock

    factory.side_effect = connection
    assert cli._run(runtime.pool) == expected
    with pytest.raises(PermissionError):
        cli._run(runtime.pool)
    assert len(seen) == calls
    with runtime.pool.connection() as conn:
        assert conn.execute("SELECT outcome FROM jefit_trial_receipts").fetchall() == [
            (expected,)
        ]
        assert conn.execute("SELECT count(*) FROM jefit_trial_attempts").fetchone() == (
            calls,
        )
        assert conn.execute(
            "SELECT connected FROM provider_connections"
        ).fetchall() == [(False,)]
        for table in (
            "jefit_imports",
            "jefit_sessions",
            "workout_source_fences",
            "application_jobs",
        ):
            assert conn.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)
        assert "synthetic-only" not in str(
            conn.execute("SELECT * FROM profile_command_targets").fetchall()
        )
    assert "synthetic-only" not in str(capsys.readouterr())
    assert {p.name for p in tmp_path.iterdir()} <= {"revoked", "consumed", "secrets"}
