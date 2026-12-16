"""Crash-safe retention commits under the shared backup lock.

The independent current receipt must never travel with a backup. A fresh
generation prevents replay of identical policies. File identity also detects
copies restored together with a matching old receipt on a live filesystem.
"""

import os
from pathlib import Path
import secrets
import stat

from pete_e.infrastructure.backup_destination import (
    Rejected,
    atomic,
    fingerprint,
    protected_json,
)
from pete_e.infrastructure.backup_report import backup_root


def receipt_path(identity):
    root = backup_root().resolve()
    directory = Path(
        os.getenv("DROPBOX_RETENTION_AUTHORITY_DIR") or root.parent / ".pete-retention"
    )
    if not directory.is_absolute() or directory.resolve().is_relative_to(root):
        raise Rejected("Retention authority must be outside the backup directory.")
    try:
        directory.mkdir(mode=0o700, exist_ok=True)
        info = directory.lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_mode & 0o077
        ):
            raise Rejected("Unsafe retention authority directory.")
    except OSError:
        raise Rejected("Retention authority directory unavailable.") from None
    return directory / (fingerprint(identity) + ".json")


def _stamp(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise Rejected("Unsafe retention record.")
    return [info.st_dev, info.st_ino, info.st_ctime_ns]


def _publish(path, data):
    atomic(path, data)
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class State(dict):
    """Transient filesystem observations are never taken from serialized state."""

    def __init__(self, identity):
        super().__init__()
        self._cleanup = False
        self.path = backup_root() / ".retention.json"
        self.receipt = receipt_path(identity) if identity else None
        self.source = _stamp(self.path)
        self.head = _stamp(self.receipt) if self.receipt else None

    def check_current(self):
        if self.source != _stamp(self.path) or (
            self.receipt and self.head != _stamp(self.receipt)
        ):
            raise Rejected("Retention records changed. Review again before continuing.")

    def _record(self):
        return dict(
            generation=self["generation"], digest=fingerprint(self), source=self.source
        )

    def load(self):
        if self.source:
            self.update(protected_json(self.path))
        record = protected_json(self.receipt) if self.head else None
        self.check_current()
        return bool(self.get("generation") and record == self._record())

    def suspend_for_cleanup(self, *, preview=None):
        """Only the live caller can continue after persisting a suspension."""
        self.check_current()
        if preview is not None and preview is not self.get("preview"):
            raise Rejected("Retention preview replaced.")
        authorized = preview is not None or self["enabled"]
        self.update(enabled=False, preview=None)
        self.commit()
        self._cleanup = authorized
        return authorized

    def consume_cleanup(self):
        self.check_current()
        if not self._cleanup:
            raise Rejected("No active retention operation.")
        self._cleanup = False

    def commit(self):
        if not self["destination"] or self.receipt != receipt_path(self["destination"]):
            raise Rejected("Retention authority changed.")
        self.check_current()
        if self.pop("reconciliation", False) and self.source:
            _publish(
                self.path.with_name(
                    ".retention-archive-" + secrets.token_hex(8) + ".json"
                ),
                protected_json(self.path),
            )
        self["generation"] = secrets.token_hex(32)
        # First durably invalidate all earlier permissions. A crash or failed
        # publish leaves no usable approval, never a fallback to an older one.
        _publish(self.receipt, {"pending": self["generation"]})
        self.head = _stamp(self.receipt)
        self.check_current()
        _publish(self.path, self)
        self.source = _stamp(self.path)
        self.check_current()
        _publish(self.receipt, self._record())
        self.head = _stamp(self.receipt)
        self.check_current()
