"""Private setup against disposable PostgreSQL. Telegram is intercepted."""

from concurrent.futures import ThreadPoolExecutor
import re
from unittest.mock import Mock

import pytest

from pete_e.application import telegram_setup
from pete_e.application.exceptions import BadRequestError, ConflictError, ForbiddenError
from pete_e.infrastructure.command_target_repository import CommandTargetRepository
from tests.integration import test_profile_commands_integration as support

pytestmark = pytest.mark.integration
runtime = support.runtime


def test_first_binding_requires_both_identities_and_only_affects_new_targets(
    runtime, monkeypatch
):
    owner = support.user(runtime, None, role="owner")
    other = support.user(runtime, None, role="owner", suffix="other")
    operator = support.user(runtime, runtime.a, suffix="operator")
    repo = CommandTargetRepository(runtime.pool)
    channel = Mock()
    channel.private_setup_destination.return_value = ("99", "123")
    channel.send_message.return_value = True
    monkeypatch.setattr(telegram_setup, "TelegramClient", lambda: channel)
    clock = Mock()
    clock.time.return_value = 599
    monkeypatch.setattr(telegram_setup, "time", clock)

    def setup(code=None, *, principal=owner, session="browser", profile=runtime.a):
        return telegram_setup.verify(
            principal, runtime.pool, session, profile, code=code
        )

    def send(operation, profile=runtime.a):
        return support.target(
            runtime, profile=profile, operation=operation, principal=owner
        )

    previous = send("morning_report_send")
    assert previous.recipients == ()
    with pytest.raises(ForbiddenError):
        setup(principal=operator)
    with pytest.raises(ForbiddenError):
        setup(profile=999999)
    channel.send_message.assert_not_called()

    message = setup()
    channel.send_message.assert_called_once()
    args, kwargs = channel.send_message.call_args
    assert kwargs == {"chat_id": "123"}
    code = re.search(r"\b[0-9]{10}\b", args[0])[0]
    assert code not in message
    for change in (
        dict(session="different"),
        dict(profile=runtime.b),
        dict(principal=other),
    ):
        with pytest.raises(BadRequestError):
            setup(code, **change)
    for destination in (("99", "124"), ("98", "123")):
        channel.private_setup_destination.return_value = destination
        with pytest.raises(BadRequestError):
            setup(code)
    channel.private_setup_destination.return_value = ("99", "123")
    clock.time.return_value = 1200
    with pytest.raises(BadRequestError):
        setup(code)
    assert send("daily").recipients == ()

    clock.time.return_value = 601

    def attempt():
        try:
            setup(code)
            return True
        except ConflictError:
            return False

    with ThreadPoolExecutor(max_workers=2) as executor:
        attempts = list(executor.map(lambda _: attempt(), range(2)))
    assert sorted(attempts) == [False, True]
    profiles = {p["id"]: p for p in repo.delivery_setup(owner)}
    assert profiles[runtime.a]["eligible"] == profiles[runtime.a]["history"] == 1
    assert profiles[runtime.b]["eligible"] == 0
    assert set(profiles[runtime.a]) == {"id", "slug", "history", "eligible"}

    manual = send("message_resend")
    assert len(manual.recipients) == 1
    for operation in ("daily", "morning_report_send", "message_resend"):
        assert send(operation).recipients == manual.recipients
    assert not send("daily", runtime.b).recipients

    sender = Mock(return_value=True)

    def deliver(target):
        repo.deliver(
            target,
            "Synthetic",
            message_key="morning",
            sender=sender,
            bot_identity=lambda: "99",
        )

    with pytest.raises(ConflictError, match="No authorized"):
        deliver(previous)
    sender.assert_not_called()
    fresh = send("morning_report_send")
    deliver(fresh)
    deliver(fresh)
    sender.assert_called_once_with("Synthetic", chat_id="123")
    with runtime.pool.connection() as conn:
        conn.execute(
            "UPDATE profile_delivery_recipients SET active=false WHERE id=%s",
            (manual.recipients[0],),
        )
    with pytest.raises(ConflictError):
        setup(code)
    with pytest.raises(ConflictError):
        repo.bind_recipient(
            principal=owner,
            profile_id=runtime.a,
            user_id=owner.user.id,
            bot_id="99",
            chat_id="123",
            telegram_user_id="123",
            first_only=True,
        )
    assert not send("daily").recipients
    channel.send_message.assert_called_once()
