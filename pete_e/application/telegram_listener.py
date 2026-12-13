"""Short-running Telegram command listener for Pete-Eebot."""

from __future__ import annotations

import json
import os
from pathlib import Path
import time
from typing import Callable, Optional, cast

from typing_extensions import Protocol

from pete_e.application.daily_summary import (
    CompatibleDailySummaryMessageBuilder,
    DailySummaryMessageBuilder,
)
from pete_e.config import settings
from pete_e.infrastructure import log_utils
from pete_e.infrastructure.di_container import get_container
from pete_e.infrastructure.telegram_client import TelegramClient


_LISTEN_LOCK_STALE_SECONDS = 15 * 60


class _OrchestratorProtocol(Protocol):
    def build_daily_summary_message(self, *, target_date=None) -> str: ...


class TelegramCommandListener:
    """Polls Telegram once and routes supported bot commands."""

    def __init__(
        self,
        *,
        offset_path: Path | str | None = None,
        orchestrator_factory: Callable[[], _OrchestratorProtocol] | None = None,
        poll_limit: int = 5,
        poll_timeout: int = 2,
        telegram_client: TelegramClient | None = None,
        summary_builder: DailySummaryMessageBuilder | None = None,
    ) -> None:
        self._offset_path = (
            Path(offset_path) if offset_path else self._default_offset_path()
        )
        self._offset_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock_path = self._offset_path.with_name(f"{self._offset_path.name}.lock")
        self._orchestrator_factory = orchestrator_factory
        self._poll_limit = max(1, int(poll_limit))
        self._poll_timeout = max(0, int(poll_timeout))
        self._orchestrator: _OrchestratorProtocol | None = None
        self._telegram_client = telegram_client or get_container().resolve(
            TelegramClient
        )
        self._summary_builder = summary_builder
        """Initialize this object."""

    @staticmethod
    def _default_offset_path() -> Path:
        history_path = settings.log_path
        return history_path.parent / "telegram_listener_offset.json"
        """Perform default offset path."""

    def _load_offset(self) -> Optional[int]:
        try:
            raw = self._offset_path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        raw = raw.strip()
        if not raw:
            return None
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            log_utils.log_message(
                f"Telegram listener offset file corrupt at {self._offset_path}; resetting.",
                "WARN",
            )
            return None
        value = data.get("last_update_id") if isinstance(data, dict) else None
        if isinstance(value, int):
            return value
        return None
        """Perform load offset."""

    def _persist_offset(self, update_id: int) -> None:
        current = self._load_offset()
        if current is not None and current >= update_id:
            return

        payload = {"last_update_id": int(update_id)}
        temp_path = self._offset_path.with_name(f"{self._offset_path.name}.tmp")
        temp_path.write_text(
            json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8"
        )
        temp_path.replace(self._offset_path)
        """Perform persist offset."""

    def _acquire_listen_lock(self) -> int | None:
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
        try:
            fd = os.open(str(self._lock_path), flags)
        except FileExistsError:
            try:
                age_seconds = time.time() - self._lock_path.stat().st_mtime
            except FileNotFoundError:
                return self._acquire_listen_lock()
            if age_seconds > _LISTEN_LOCK_STALE_SECONDS:
                try:
                    self._lock_path.unlink()
                except FileNotFoundError:
                    pass
                except OSError as exc:
                    log_utils.log_message(
                        f"Failed to remove stale Telegram listener lock: {exc}", "WARN"
                    )
                    return None
                return self._acquire_listen_lock()
            return None

        os.write(fd, f"{os.getpid()} {int(time.time())}\n".encode("ascii"))
        return fd

    def _release_listen_lock(self, fd: int) -> None:
        try:
            os.close(fd)
        finally:
            try:
                self._lock_path.unlink()
            except FileNotFoundError:
                pass
            except OSError as exc:
                log_utils.log_message(
                    f"Failed to remove Telegram listener lock: {exc}", "WARN"
                )
        """Perform release listen lock."""

    def _next_offset(self) -> Optional[int]:
        last = self._load_offset()
        if last is None:
            return None
        return last + 1
        """Perform next offset."""

    def _get_orchestrator(self) -> _OrchestratorProtocol:
        if self._orchestrator is not None:
            return self._orchestrator
        if self._orchestrator_factory is not None:
            self._orchestrator = self._orchestrator_factory()
            return self._orchestrator
        from pete_e.application.orchestrator import Orchestrator  # lazy import

        self._orchestrator = Orchestrator()
        return self._orchestrator
        """Perform get orchestrator."""

    def _handle_summary(self) -> str:
        summary = self._get_summary_builder().build_daily_summary_message()
        summary_text = (summary or "").strip()
        if not summary_text:
            return "No summary is available yet."
        return summary_text
        """Perform handle summary."""

    def _get_summary_builder(self) -> DailySummaryMessageBuilder:
        if self._summary_builder is not None:
            return self._summary_builder
        orchestrator = self._get_orchestrator()
        authoritative = getattr(orchestrator, "build_daily_summary_message", None)
        if callable(authoritative):
            self._summary_builder = cast(DailySummaryMessageBuilder, orchestrator)
        else:
            self._summary_builder = CompatibleDailySummaryMessageBuilder(
                orchestrator,
                warning_sink=lambda message: log_utils.log_message(message, "WARN"),
            )
        return self._summary_builder

    def _extract_command(self, text: str) -> Optional[str]:
        stripped = text.strip()
        if not stripped.startswith("/"):
            return None
        head = stripped.split()[0]
        command = head.split("@", 1)[0]
        return command.lower()
        """Perform extract command."""

    def listen_once(self) -> int:
        """Fetch a batch of updates, handle commands, and persist the offset."""

        lock_fd = self._acquire_listen_lock()
        if lock_fd is None:
            log_utils.log_message(
                "Telegram listener already running; skipping this poll.", "INFO"
            )
            return 0

        try:
            return self._listen_once_locked()
        finally:
            self._release_listen_lock(lock_fd)

    def _listen_once_locked(self) -> int:
        from uuid import NAMESPACE_URL, uuid5
        from pete_e.application.profile_commands import prepare_command, run_target
        from pete_e.domain.auth import AuthenticatedPrincipal
        from pete_e.infrastructure.command_target_repository import (
            CommandTargetRepository,
        )
        from pete_e.infrastructure.user_repository import PostgresUserRepository
        from pete_e.application.exceptions import ApplicationError

        repository = CommandTargetRepository()
        # getUpdates belongs to one bot across all profiles and workers. Retain the
        # filesystem guard as local compatibility; PostgreSQL is the cross-host lock.
        with repository.pool.connection() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(1600160019)")
            bot_id = self._telegram_client.get_identity()
            updates = self._telegram_client.get_updates(
                offset=self._next_offset(),
                limit=self._poll_limit,
                timeout=self._poll_timeout,
            )
            handled = 0
            for update in sorted(updates, key=lambda row: row.get("update_id", -1)):
                update_id = update.get("update_id")
                message = update.get("message") or {}
                words = str(message.get("text") or "").split()
                if not isinstance(update_id, int):
                    continue
                command = self._extract_command(words[0]) if words else None
                if command not in {"/summary", "/sync", "/lets-begin"}:
                    self._persist_offset(update_id)
                    continue
                try:
                    recipient = repository.telegram_target(
                        bot_id=bot_id,
                        user_id=(message.get("from") or {}).get("id"),
                        chat_id=(message.get("chat") or {}).get("id"),
                        profile_slug=words[1] if len(words) == 2 else None,
                    )
                    user = PostgresUserRepository(pool=repository.pool).get_user_by_id(
                        recipient["user_id"]
                    )
                    if user is None or not user.is_active:
                        self._persist_offset(update_id)
                        continue
                    operation = {
                        "/summary": "message_resend",
                        "/sync": "daily",
                        "/lets-begin": "lets_begin",
                    }[command]
                    parameters = {"reply_recipient": str(recipient["id"])}
                    if command == "/summary":
                        parameters["message_type"] = "summary"
                    if command == "/sync":
                        parameters["days"] = 1
                    target = prepare_command(
                        principal=AuthenticatedPrincipal.for_user(user),
                        operation=operation,
                        parameters=parameters,
                        profile_id=recipient["profile_id"],
                        request_key=str(
                            uuid5(NAMESPACE_URL, f"telegram:{bot_id}:{update_id}")
                        ),
                        repository=repository,
                    )
                except ApplicationError:
                    # Nondisclosing denial; never reply to an unbound sender or global chat.
                    self._persist_offset(update_id)
                    continue
                # A durable target exists before acknowledgement. Failed work remains
                # explicitly retryable by its target UUID without replaying another user.
                self._persist_offset(update_id)
                try:
                    run_target(target)
                except Exception as exc:
                    log_utils.log_message(
                        f"Telegram target {target.id} failed: {type(exc).__name__}",
                        "ERROR",
                    )
                handled += 1
            return handled
