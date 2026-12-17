from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault(
    "DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/postgres"
)

from pete_e.application.telegram_listener import TelegramCommandListener


def _make_update(update_id: int, text: str, chat_id: int = 123456) -> dict:
    return {
        "update_id": update_id,
        "message": {
            "message_id": update_id,
            "date": 1695270000,
            "chat": {"id": chat_id},
            "from": {"id": chat_id},
            "text": text,
        },
    }
    """Perform make update."""


class StubTelegramClient:
    def __init__(self, *, updates: list[dict] | None = None) -> None:
        self.updates = updates or []
        self.sent_messages: list[str] = []
        self.alerts: list[str] = []
        self.get_updates_calls: list[dict[str, int | None]] = []
        self.send_result = True
        self.alert_result = True
        """Initialize this object."""

    def get_identity(self):
        return "99"

    def get_updates(self, *, offset=None, limit, timeout):  # type: ignore[override]
        self.get_updates_calls.append(
            {
                "offset": offset,
                "limit": limit,
                "timeout": timeout,
            }
        )
        return list(self.updates)
        """Perform get updates."""

    def send_message(self, message: str) -> bool:
        self.sent_messages.append(message)
        return self.send_result
        """Perform send message."""

    def send_alert(self, message: str) -> bool:
        self.alerts.append(message)
        return self.alert_result
        """Perform send alert."""

    """Represent StubTelegramClient."""


class OffsetAwareTelegramClient(StubTelegramClient):
    def get_updates(self, *, offset=None, limit, timeout):  # type: ignore[override]
        self.get_updates_calls.append(
            {
                "offset": offset,
                "limit": limit,
                "timeout": timeout,
            }
        )
        if offset is not None:
            return [
                update
                for update in self.updates
                if update.get("update_id", -1) >= offset
            ]
        return list(self.updates)
        """Perform get updates."""

    """Represent OffsetAwareTelegramClient."""


class StubSummaryBuilder:
    def __init__(self, callback=None) -> None:
        self.callback = callback or (lambda target_date: "Daily summary ready")
        self.targets: list[date | None] = []

    def build_daily_summary_message(self, target_date: date | None = None) -> str:
        self.targets.append(target_date)
        return self.callback(target_date)


@pytest.mark.parametrize(
    ("summary", "expected"),
    [
        (None, "No summary is available yet."),
        (" \n", "No summary is available yet."),
        ("  Daily summary ready \n", "Daily summary ready"),
    ],
)
def test_summary_handler_trims_and_uses_exact_empty_fallback(
    tmp_path: Path,
    summary: object,
    expected: str,
) -> None:
    builder = StubSummaryBuilder(lambda target_date: summary)
    listener = TelegramCommandListener(
        offset_path=tmp_path / "offset.json",
        telegram_client=StubTelegramClient(),
        summary_builder=builder,
    )

    assert listener._handle_summary() == expected
    assert builder.targets == [None]


def test_summary_handler_defaults_to_the_orchestrator_builder(tmp_path: Path) -> None:
    calls: list[date | None] = []
    orchestrator = SimpleNamespace(
        build_daily_summary_message=lambda target_date=None: calls.append(target_date)
        or "orchestrated summary"
    )
    listener = TelegramCommandListener(
        offset_path=tmp_path / "offset.json",
        telegram_client=StubTelegramClient(),
        orchestrator_factory=lambda: orchestrator,
    )

    assert listener._handle_summary() == "orchestrated summary"
    assert calls == [None]


def test_summary_handler_retains_duck_typed_orchestrator_fallback(
    tmp_path: Path,
) -> None:
    requested: list[date | None] = []
    orchestrator = SimpleNamespace(
        dal=None,
        get_daily_summary=lambda target_date=None: requested.append(target_date)
        or "legacy summary",
    )
    listener = TelegramCommandListener(
        offset_path=tmp_path / "offset.json",
        telegram_client=StubTelegramClient(),
        orchestrator_factory=lambda: orchestrator,
    )

    assert listener._handle_summary() == "legacy summary"
    assert requested == [None]


@pytest.fixture
def command_port(monkeypatch):
    from contextlib import nullcontext
    from pete_e.application import profile_commands
    from pete_e.infrastructure import command_target_repository, user_repository
    from pete_e.domain.auth import AuthUser
    from pete_e.application.exceptions import ForbiddenError

    commands = []
    executed = []
    pool = SimpleNamespace(
        connection=lambda: nullcontext(SimpleNamespace(execute=lambda *a: None))
    )

    def resolve(**kw):
        if kw != dict(bot_id="99", user_id=42, chat_id=42, profile_slug="alice"):
            raise ForbiddenError()
        return dict(id="recipient", user_id=1, profile_id=7)

    repository = SimpleNamespace(pool=pool, telegram_target=resolve)
    monkeypatch.setattr(
        command_target_repository, "CommandTargetRepository", lambda: repository
    )
    monkeypatch.setattr(
        user_repository,
        "PostgresUserRepository",
        lambda **kw: SimpleNamespace(
            get_user_by_id=lambda uid: AuthUser(
                id=uid,
                username="alice",
                email=None,
                display_name=None,
                roles=("operator",),
                is_active=True,
            )
        ),
    )

    def prepare(**kw):
        commands.append(kw)
        return SimpleNamespace(id=kw["request_key"], operation=kw["operation"])

    monkeypatch.setattr(profile_commands, "prepare_command", prepare)
    monkeypatch.setattr(
        profile_commands, "run_target", lambda target: executed.append(target)
    )
    return SimpleNamespace(
        commands=commands, executed=executed, module=profile_commands
    )


@pytest.mark.parametrize(
    ("command", "operation"),
    [("/summary", "message_resend"), ("/sync", "daily")],
)
def test_listener_prepares_explicit_target_before_ack_and_execution(
    tmp_path, command_port, monkeypatch, command, operation
):
    path = tmp_path / "offset.json"
    client = StubTelegramClient(
        updates=[_make_update(42, command + " alice", chat_id=42)]
    )

    def execute(target):
        assert json.loads(path.read_text())["last_update_id"] == 42
        assert command_port.commands[0]["profile_id"] == 7
        command_port.executed.append(target)

    monkeypatch.setattr(command_port.module, "run_target", execute)
    listener = TelegramCommandListener(
        offset_path=path, telegram_client=client, poll_timeout=0
    )
    assert listener.listen_once() == 1
    assert command_port.executed[0].operation == operation
    saved = command_port.commands[0]
    assert saved["principal"].user.id == 1
    assert saved["parameters"]["reply_recipient"] == "recipient"
    assert (
        client.sent_messages == []
    )  # delivery is inside the retained target dispatcher


@pytest.mark.parametrize(
    "text,chat",
    [("/summary", 42), ("/summary alice", 999), ("/sync bob", 42), ("hello", 42), ("/lets-begin alice", 42), ("/lets-begin@pete alice", 42)],
)
def test_unbound_or_implicit_commands_advance_offset_without_work(
    tmp_path, command_port, text, chat
):
    path = tmp_path / "offset.json"
    client = StubTelegramClient(updates=[_make_update(43, text, chat_id=chat)])
    assert (
        TelegramCommandListener(offset_path=path, telegram_client=client).listen_once()
        == 0
    )
    assert command_port.commands == [] and command_port.executed == []
    assert client.sent_messages == []
    assert json.loads(path.read_text())["last_update_id"] == 43


def test_second_listener_uses_retained_offset(tmp_path, command_port):
    path = tmp_path / "offset.json"
    updates = [_make_update(44, "/summary alice", chat_id=42)]
    first = OffsetAwareTelegramClient(updates=updates)
    second = OffsetAwareTelegramClient(updates=updates)
    assert (
        TelegramCommandListener(offset_path=path, telegram_client=first).listen_once()
        == 1
    )
    assert (
        TelegramCommandListener(offset_path=path, telegram_client=second).listen_once()
        == 0
    )
    assert second.get_updates_calls[0]["offset"] == 45
    assert len(command_port.executed) == 1


def test_failed_execution_keeps_durable_identity_without_unjournaled_reply(
    tmp_path, command_port, monkeypatch
):
    path = tmp_path / "offset.json"
    client = StubTelegramClient(
        updates=[_make_update(45, "/summary alice", chat_id=42)]
    )

    def fail(target):
        assert json.loads(path.read_text())["last_update_id"] == 45
        raise RuntimeError("synthetic failed delivery")

    monkeypatch.setattr(command_port.module, "run_target", fail)
    assert (
        TelegramCommandListener(offset_path=path, telegram_client=client).listen_once()
        == 1
    )
    assert len(command_port.commands) == 1 and client.sent_messages == []


def test_storage_failure_does_not_acknowledge_update(
    tmp_path, command_port, monkeypatch
):
    path = tmp_path / "offset.json"
    client = StubTelegramClient(
        updates=[_make_update(46, "/summary alice", chat_id=42)]
    )

    def fail(**kw):
        raise RuntimeError("synthetic database failure")

    monkeypatch.setattr(command_port.module, "prepare_command", fail)
    with pytest.raises(RuntimeError):
        TelegramCommandListener(offset_path=path, telegram_client=client).listen_once()
    assert not path.exists() and not command_port.executed


def test_existing_listener_lock_skips_poll(tmp_path: Path) -> None:
    offset_file = tmp_path / "offset.json"
    lock_file = tmp_path / "offset.json.lock"
    lock_file.write_text("other-process\n", encoding="utf-8")
    client = StubTelegramClient(updates=[_make_update(901, "/summary", chat_id=42)])

    listener = TelegramCommandListener(
        offset_path=offset_file,
        poll_limit=5,
        poll_timeout=0,
        telegram_client=client,
    )

    assert listener.listen_once() == 0
    assert client.get_updates_calls == []
    assert lock_file.exists()
    """Perform test existing listener lock skips poll."""
