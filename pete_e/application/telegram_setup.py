"""First recipient only. No browser-supplied Telegram identity or report fallback."""

import hashlib
import hmac
import re
import time

from pete_e.application.exceptions import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    ServiceUnavailableError,
)
from pete_e.config import settings
from pete_e.infrastructure.command_target_repository import CommandTargetRepository
from pete_e.infrastructure.telegram_client import TelegramClient


def overview(principal, pool):
    if not principal.is_owner:
        raise ForbiddenError()
    return CommandTargetRepository(pool).delivery_setup(principal)


def verify(principal, pool, session, profile_id, *, code=None):
    """A short-lived chat proof binds this browser session to one profile."""
    if not principal.is_owner or not session:
        raise ForbiddenError()
    row = next((p for p in overview(principal, pool) if p["id"] == profile_id), None)
    if not row:
        raise ForbiddenError()
    if row["history"]:
        raise ConflictError(
            "Recipient history exists. Review delivery settings on the server."
        )
    if code is not None and not re.fullmatch(r"[0-9]{10}", code):
        raise BadRequestError("Enter the ten-digit Telegram code.")

    client = TelegramClient()
    try:
        bot, chat = client.private_setup_destination()
    except Exception:
        raise ServiceUnavailableError(
            "Cannot verify the configured private Telegram chat and bot."
        ) from None

    def proof(window):
        # Separate from all other tokens. The browser knows the session but
        # cannot derive the code. No plaintext challenge or chat ID in storage.
        message = f"pete-recipient-v1:{principal.user.id}:{profile_id}:{bot}:{chat}:{window}:{session}"
        key = settings.TELEGRAM_TOKEN.get_secret_value().encode()
        digest = hmac.digest(key, message.encode(), hashlib.sha256)
        return f"{int.from_bytes(digest[:8], 'big') % 10**10:010d}"

    window = int(time.time()) // 300
    if code is None:
        try:
            sent = client.send_message(
                f"Pete Eebot private delivery code {proof(window)}. "
                "Use only in your own Pete account within five minutes. "
                "Never share it. Ignore this message if you did not request setup.",
                chat_id=chat,
            )
        except Exception:
            sent = False
        if not sent:
            raise ServiceUnavailableError(
                "Could not confirm code delivery. Check Telegram before trying again."
            )
        return "Check your private Telegram chat for the ten-digit code."

    if not any(hmac.compare_digest(code, proof(w)) for w in (window, window - 1)):
        raise BadRequestError(
            "Code invalid or expired. Check the profile and browser session."
        )
    CommandTargetRepository(pool).bind_recipient(
        principal=principal,
        profile_id=profile_id,
        user_id=principal.user.id,
        bot_id=bot,
        telegram_user_id=chat,
        chat_id=chat,
        first_only=True,
    )
    return "Telegram linked for future requests. No earlier jobs were retried."
