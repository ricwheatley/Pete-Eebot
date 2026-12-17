"""Owner-only reports and the deploy hook, with no outbound requests."""

import os
import shutil
import subprocess
import sys

import pytest
from fastapi import HTTPException

from pete_e.api_routes import dependencies, web
from pete_e.domain.auth import ROLE_OWNER, ROLE_OPERATOR
from pete_e.infrastructure import backup_report, maintenance
from tests.test_web_console import (
    _JobService,
    _Request,
    _UserService,
    _body,
    _install_console_services,
    _user,
)

pytestmark = pytest.mark.contract


def session(monkeypatch, role=ROLE_OWNER):
    service = _UserService(_user(role))
    _install_console_services(monkeypatch, service)
    jobs = _JobService()
    monkeypatch.setattr(dependencies, "get_job_service", lambda: jobs)
    monkeypatch.setattr(
        dependencies, "audit_command_event", lambda *args, **kwargs: None
    )
    csrf = dependencies.generate_csrf_token(service.token)
    request = _Request(
        path="/console/maintenance/run",
        method="POST",
        headers={dependencies.CSRF_HEADER_NAME: csrf},
        cookies={
            dependencies.session_cookie_name(): service.token,
            dependencies.csrf_cookie_name(): csrf,
        },
    )
    return jobs, request


def test_reports_are_installed_and_queued(monkeypatch):
    jobs, request = session(monkeypatch)
    page = _body(web.console_maintenance(request))
    for key, task in maintenance.PACKAGES.items():
        assert task.title in page
        response = web.console_run_maintenance(request, {"package": key})
        assert response["status"] == "queued"
        assert jobs.enqueued[-1]["request_summary"]["package"] == key
    assert jobs.enqueued[0]["callback"]().startswith("System free")
    request.headers.clear()
    with pytest.raises(HTTPException) as error:
        web.console_run_maintenance(request, {"package": "backup"})
    assert error.value.status_code == 403


def test_only_owner_can_run_and_view_reports(monkeypatch):
    jobs, request = session(monkeypatch, ROLE_OPERATOR)
    with pytest.raises(HTTPException):
        web.console_maintenance(request)
    with pytest.raises(Exception) as error:
        web.console_run_maintenance(request, {"package": "backup"})
    assert (
        getattr(error.value, "status_code", getattr(error.value, "http_status", None))
        == 403
    )
    assert not jobs.enqueued


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"package": "unknown"},
        {"package": ["backup"]},
        {"package": "backup", "path": "/tmp/file"},
        {"package": "apple", "command": "custom"},
    ],
)
def test_report_rejects_unregistered_work(monkeypatch, payload):
    jobs, request = session(monkeypatch)
    with pytest.raises(HTTPException) as error:
        web.console_run_maintenance(request, payload)
    assert error.value.status_code == 400 and not jobs.enqueued


def test_no_raw_diagnostic_errors(monkeypatch, tmp_path):
    log = tmp_path / "deploy.log"
    log.write_text(
        "Backing up PostgreSQL before schema upgrade...\nprivate-value Permission denied\nERROR: Deploy failed at line 158"
    )
    monkeypatch.setenv("LOGFILE", str(log))
    report = backup_report.report()
    assert "permission denied" in report and "private-value" not in report

    def fail():
        raise ValueError("private-value")

    with pytest.raises(RuntimeError, match="Report unavailable") as err:
        maintenance.execute(maintenance.Package("Failure", "", fail))
    assert "private-value" not in str(err.value)


@pytest.mark.parametrize(
    "case", ["dump", "empty", "invalid", "encryption", "quota", "ok", "disabled"]
)
def test_deploy_telegram_and_backup_barrier(tmp_path, case, monkeypatch):
    # Execute the tracked shell script with a local fake host. No git updates,
    # network, service manager, crontab, database or Telegram calls.
    app = tmp_path / "current"
    bin_dir = tmp_path / "venv/bin"
    for directory in (
        app / ".git",
        app / "scripts",
        app / "pete_e/infrastructure",
        app / "pete_e/resources",
        bin_dir,
    ):
        directory.mkdir(parents=True)
    for name in ("uv.lock", "pyproject.toml", ".env"):
        (app / name).touch()
    (bin_dir / "activate").touch()
    shutil.copy(backup_report.__file__, app / "pete_e/infrastructure/backup_report.py")

    def executable(path, body):
        path.write_text("#!/bin/bash\nset -eu\n" + body + "\n")
        path.chmod(0o700)

    executable(
        bin_dir / "git",
        """case "$1" in
remote) echo "$PETEEEBOT_DEPLOY_GIT_REMOTE_URL";;
rev-parse) echo "$GITHUB_COMMIT_SHA";;
log) echo checked;;
*) exit 2;;
esac""",
    )
    executable(bin_dir / "uv", 'echo "uv 0.13.4"')
    executable(bin_dir / "sudo", 'echo restart >> "$TRACE"')
    executable(
        bin_dir / "python3",
        """case "$1" in
-I) if [[ "${3:-}" == --ready ]]; then exit 0; fi
    if [[ "${3:-}" == pete_e.cli.release_check ]]; then
        echo "compare $4" >> "$TRACE"
        [[ "$CASE" != disabled ]]
        exit
    fi
    exec "$REAL_PYTHON" "$@";;
-m) echo "$*" >> "$TRACE";;
*/upload_backup_to_dropbox.py)
    echo upload >> "$TRACE"
    if [[ "$CASE" == quota ]]; then echo 'private-value insufficient_space' >&2; exit 1; fi;;
*) echo "$2" >> "$MESSAGES";;
esac""",
    )
    shutil.copy("scripts/backup_db.sh", app / "scripts/backup_db.sh")
    executable(
        bin_dir / "pg_dump",
        """
if [[ "$CASE" == dump ]]; then echo "private-value No space left on device" >&2; exit 7; fi
if [[ "$CASE" == empty ]]; then touch "$3"; else echo archive > "$3"; fi
""",
    )
    executable(bin_dir / "pg_restore", '[[ "$1" == --list && "$CASE" != invalid ]]')
    executable(
        bin_dir / "openssl",
        """
[[ "$CASE" != encryption ]] || exit 1
while [[ "$1" != -out ]]; do shift; done
echo encrypted > "$2"
""",
    )
    root = tmp_path / "backups"
    monkeypatch.setenv("BACKUP_ROOT", str(root))
    old = root / "postgres/pete_eebot_20200101T000000Z.dump"
    old.parent.mkdir(parents=True)
    old.write_text("preserved")
    os.utime(old, (1, 1))
    (app / ".env").write_text("DATABASE_URL=local-test\nRETENTION_WEEKS=1\n")
    (app / "scripts/send_telegram_message.py").touch()
    trace, messages = tmp_path / "trace", tmp_path / "messages"
    env = dict(
        CASE=case,
        HOME=str(tmp_path),
        SCHEMA_BACKUP_BEFORE_UPGRADE="0",
        BACKUP_CLOUD_UPLOAD="0" if case == "disabled" else "1",
        BACKUP_ENCRYPTION_PASSPHRASE="test-only",
        PATH=f"{bin_dir}:/usr/bin:/bin",
        APP_ROOT=str(app),
        PROJECT_ROOT=str(tmp_path),
        ENV_FILE=str(app / ".env"),
        VENV_ROOT=str(tmp_path / "venv"),
        UV_BIN=str(bin_dir / "uv"),
        LOGFILE=str(tmp_path / "deploy.log"),
        LOCKFILE=str(tmp_path / "lock"),
        SKIP_GIT_UPDATE="1",
        PETEEEBOT_DEPLOY_GIT_REMOTE_URL="test-repository",
        GITHUB_EVENT_NAME="push",
        GITHUB_REF="refs/heads/main",
        GITHUB_COMMIT_SHA="a" * 40,
        REAL_PYTHON=sys.executable,
        TRACE=str(trace),
        MESSAGES=str(messages),
        DEPLOY_LOG_ATTACHED="1",
    )
    result = subprocess.run(
        ["bash", "pete_e/resources/deploy.sh"],
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert old.read_text() == "preserved"
    message = messages.read_text()
    assert "private-value" not in message
    actions = trace.read_text()
    sha, stamped = (app / "pete_e/resources/build.txt").read_text().split()
    assert sha == env["GITHUB_COMMIT_SHA"] and stamped.isdigit()
    if case in {"dump", "empty", "invalid", "encryption"}:
        assert "compare" not in actions
        assert result.returncode != 0
        assert "No migration or restart" in message
        assert all(step not in actions for step in ("upgrade", "restart", "upload"))
        if case == "dump":
            assert result.returncode == 7 and "space exhausted" in message
        return
    assert result.returncode == 0, result.stderr
    assert (root / "postgres/latest.dump").read_text().strip() == "archive"
    assert "readiness passed" in message and "Local backup completed" in message
    assert "upgrade" in actions and "restart" in actions
    assert actions.index("cron_manager") < actions.index(f"compare {sha}") < actions.index("restart")
    assert ("schedule comparison unconfirmed" in result.stdout) == (case == "disabled")
    assert ("upload" in actions) == (case != "disabled")
    status = backup_report.upload_status()
    if case == "quota":
        assert "Dropbox storage full" in message and "Deploy warning" in message
        assert "upload failed" in status
        assert "private-value" not in status
        standalone = subprocess.run(
            [str(app / "scripts/backup_db.sh")],
            env={**env, "BACKUP_ROOT": str(tmp_path / "standalone")},
            capture_output=True,
            timeout=10,
        )
        assert standalone.returncode == 1
        assert b"Dropbox backup upload failed" in standalone.stdout
    else:
        label = "disabled" if case == "disabled" else "completed"
        assert label in status and f"Dropbox upload {label}" in message
        assert "Deploy warning" not in message


@pytest.mark.parametrize(
    "body,expected", [(b'{"ok":true}', True), (b'{"ok":false}', False), (b"bad", False)]
)
def test_local_readiness(monkeypatch, body, expected):
    from unittest.mock import MagicMock

    client = MagicMock()
    response = client.getresponse.return_value
    response.status = 200
    response.read.return_value = body
    connection = MagicMock(return_value=client)
    monkeypatch.setattr("http.client.HTTPConnection", connection)
    monkeypatch.setattr("time.sleep", lambda _: None)
    assert backup_report.ready() is expected
    connection.assert_called_with("127.0.0.1", 8000, timeout=2)
    assert client.close.call_count == (1 if expected else 10)


def test_activation_is_explicit_owner_only_and_uses_private_input(monkeypatch):
    from uuid import uuid4
    from unittest.mock import Mock

    grant = str(uuid4())
    payload = dict(grant=grant, first="2026-12-14", confirmation="ENABLE JEFIT")
    run = Mock()
    monkeypatch.setattr(subprocess, "run", run)
    _, operator = session(monkeypatch, ROLE_OPERATOR)
    for action in [
        lambda: web.console_jefit_setup(operator),
        lambda: web.console_jefit_activate(operator, payload),
    ]:
        with pytest.raises(HTTPException) as denied:
            action()
        assert denied.value.status_code == 403
    _, owner = session(monkeypatch)
    for bad in [
        dict(payload, confirmation=""),
        dict(payload, first="tomorrow"),
        dict(payload, grant="x"),
        dict(payload, command="x"),
    ]:
        with pytest.raises(HTTPException) as denied:
            web.console_jefit_activate(owner, bad)
        assert denied.value.status_code == 400
    run.assert_not_called()
    assert "activated" in web.console_jefit_activate(owner, payload)["summary"]
    assert run.call_args.args[0] == [sys.executable, "-m", "pete_e.cli.jefit_activate"]
    assert grant.encode() in run.call_args.kwargs["input"]
    run.side_effect = subprocess.TimeoutExpired("child", 30)
    with pytest.raises(HTTPException) as denied:
        web.console_jefit_activate(owner, payload)
    assert denied.value.status_code == 409
    owner.headers.clear()
    with pytest.raises(HTTPException) as denied:
        web.console_jefit_activate(owner, payload)
    assert denied.value.status_code == 403
    assert run.call_count == 2


def test_activation_preview_fails_closed(monkeypatch):
    from pete_e.infrastructure import jefit_setup, postgres_dal

    _, owner = session(monkeypatch)
    monkeypatch.setattr(postgres_dal, "get_pool", lambda: None)
    monkeypatch.setattr(jefit_setup, "previews", lambda *args: [])
    page = _body(web.console_jefit_setup(owner))
    assert "No eligible daily grant" in page and "ENABLE JEFIT" not in page

    def unavailable(*args):
        raise RuntimeError("private-value")

    monkeypatch.setattr(jefit_setup, "previews", unavailable)
    page = _body(web.console_jefit_setup(owner))
    assert "ledger is unavailable" in page and "private-value" not in page


def test_retention_controls(monkeypatch, tmp_path):
    from pete_e.infrastructure import backup_retention as r
    from tests.test_backup_retention import Remote

    monkeypatch.setenv("BACKUP_ROOT", str(tmp_path))
    monkeypatch.setattr(r, "client", Remote)
    monkeypatch.setattr(r, "destination", lambda: {"folder": "id:base"})
    jobs, request = session(monkeypatch)
    assert "PRUNE AND ENABLE" not in _body(web.console_backups(request))
    payload = {"action": "preview", **r.DEFAULT}
    web.console_backup_manage(request, payload)
    jobs.enqueued[-1]["callback"]()
    page = _body(web.console_backups(request))
    assert "PRUNE AND ENABLE" in page and "postgres_20200101T010000Z.enc" in page
    for bad in (
        {**payload, "days": 0},
        {"action": "approve"},
        {"action": "backup", "confirmation": "yes"},
    ):
        with pytest.raises(HTTPException):
            web.console_backup_manage(request, bad)
    request.headers.clear()
    with pytest.raises(HTTPException):
        web.console_backup_manage(request, payload)
    jobs, request = session(monkeypatch, ROLE_OPERATOR)
    with pytest.raises(HTTPException):
        web.console_backups(request)
    with pytest.raises(Exception):
        web.console_backup_manage(request, payload)
    assert not jobs.enqueued
