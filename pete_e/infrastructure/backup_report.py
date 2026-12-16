"""Bounded diagnostics for the console and the pre-migration deployment hook.

Keep this file runnable with isolated Python and the standard library alone.
Only constant categories and filesystem statistics may leave this module.
"""

from datetime import datetime, timezone
import os
from pathlib import Path
import shutil
import sys

# Never return arbitrary log lines, paths, command arguments or exception text.
_ERRORS = (
    ("dropbox backup destination unenrolled", "Dropbox destination unenrolled"),
    ("dropbox api permissions insufficient", "Dropbox permissions insufficient"),
    ("dropbox credentials revoked", "Dropbox credentials rejected"),
    ("dropbox account mismatch", "Dropbox account mismatch"),
    ("dropbox namespace mismatch", "Dropbox namespace mismatch"),
    ("dropbox destination pin", "Dropbox destination pin mismatch"),
    ("dropbox backup folder", "Dropbox backup folder mismatch"),

    ("empty postgresql archive", "empty PostgreSQL archive"),
    ("pg_restore:", "archive validation failed"),
    ("another backup is running", "another backup is running"),
    ("no space left", "disk or inode space exhausted"),
    ("disk quota exceeded", "disk quota exceeded"),
    ("read-only file system", "read-only filesystem"),
    ("permission denied", "permission denied"),
    ("version mismatch", "PostgreSQL client/server version mismatch"),
    ("pg_dump is not available", "pg_dump missing"),
    ("password authentication failed", "database authentication failed"),
    ("connection refused", "database connection refused"),
    ("database connection details are incomplete", "database settings incomplete"),
    ("could not translate host", "database hostname lookup failed"),
    ("invalid_grant", "provider authorization rejected"),
    ("insufficient_space", "Dropbox storage full"),
    ("expired_access_token", "Dropbox token expired"),
    ("backup_encryption", "backup encryption configuration error"),
    ("pg_dump: error", "pg_dump error"),
    ("traceback (most recent call last)", "backup helper error"),
)


def classify(text):
    lower = text.lower()
    for pattern, label in _ERRORS:
        if pattern in lower:
            return label
    if (
        "uploading encrypted backup" in lower
        and "dropbox backup upload completed" not in lower
    ):
        return "last stage reached was cloud upload"
    if "database backup created" in lower:
        return "database dump written, later step failed"
    return "cause undetermined"


def backup_root():
    return Path(
        os.environ.get("BACKUP_ROOT")
        or Path(os.environ.get("PROJECT_ROOT") or "/opt/myapp") / "backups"
    )


def dump_dir():
    return Path(os.environ.get("DB_BACKUP_DIR") or backup_root() / "postgres")


def storage():
    lines = []
    for label, path in (("System", Path("/")), ("Backup", dump_dir())):
        try:
            while not path.exists() and path != path.parent:
                path = path.parent
            free = shutil.disk_usage(path).free
            lines.append(f"{label} free {free / 2**30:.2f} GiB")
        except OSError:
            lines.append(f"{label} free space unavailable")
    try:
        dump = (dump_dir() / "latest.dump").stat()
        when = datetime.fromtimestamp(dump.st_mtime, timezone.utc)
        lines.append(
            f"Latest dump {when:%Y-%m-%d %H:%M} UTC ({dump.st_size / 2**20:.1f} MiB)"
        )
    except (OSError, ValueError, OverflowError):
        lines.append("Latest dump unavailable")
    return " · ".join(lines)


def last_failure():
    path = Path(os.environ.get("LOGFILE") or "/var/log/pete_eebot/deploy.log")
    try:
        if not path.is_file():
            return "Deploy log unavailable"
        with path.open("rb") as stream:
            stream.seek(max(0, os.fstat(stream.fileno()).st_size - 262144))
            runs = (
                stream.read(262144)
                .decode(errors="replace")
                .split("---- Deploy run at ")
            )
    except OSError:
        return "Deploy log unavailable"
    for run in reversed(runs):
        _, marker, stage = run.partition(
            "Backing up PostgreSQL before schema upgrade..."
        )
        if (
            marker
            and "Applying authoritative database migrations..." not in stage
            and "Deploy failed" in stage
        ):
            return "Last backup failure in recent deploy log · " + classify(stage)
    return "No backup failure found in recent deploy log"


def upload_status():
    labels = {
        b"retention_failed": "verified, WARNING · retention incomplete",
        b"completed": "completed",
        b"failed": "WARNING · upload failed, local backup retained",
        b"pending": "started, completion unconfirmed",
        b"disabled": "disabled",
    }
    try:
        with (backup_root() / ".dropbox-status").open("rb") as stream:
            when = datetime.fromtimestamp(
                os.fstat(stream.fileno()).st_mtime, timezone.utc
            )
            label = labels[stream.read(32).strip()]
        return f"Dropbox backup · historical job only (destination unverified) · {label} · {when:%Y-%m-%d %H:%M} UTC"
    except (OSError, KeyError, ValueError, OverflowError):
        return "Dropbox backup status unavailable"


def report():
    return "\n".join((storage(), upload_status(), last_failure()))


def ready():
    from http.client import HTTPConnection, HTTPException
    import json
    import time

    for _ in range(10):
        client = HTTPConnection("127.0.0.1", 8000, timeout=2)
        try:
            client.request("GET", "/readyz?timeout=1")
            response = client.getresponse()
            if (
                response.status == 200
                and json.loads(response.read(1024)).get("ok") is True
            ):
                return True
        except (OSError, HTTPException, ValueError, AttributeError):
            pass
        finally:
            client.close()
        time.sleep(1)
    return False


if __name__ == "__main__":
    if sys.argv[1:] == ["--ready"]:
        sys.exit(0 if ready() else 1)
    if sys.argv[1:] == ["--backup"]:
        # Send the original stream only to the existing local deployment log.
        tail = ""
        for chunk in iter(lambda: sys.stdin.buffer.read1(8192), b""):
            sys.stderr.buffer.write(chunk)
            sys.stderr.buffer.flush()
            tail = (tail + chunk.decode(errors="replace"))[-65536:]
        if tail.rstrip().endswith(
            "WARNING: Dropbox backup upload failed. Local backup retained."
        ):
            print("WARNING · Dropbox upload failed · " + classify(tail))
        elif "Verified Dropbox backup, retention incomplete." in tail:
            print("Dropbox upload verified · WARNING · retention incomplete")
        elif "Dropbox backup upload completed." in tail:
            print("Dropbox upload completed")
        elif "Dropbox backup upload disabled." in tail:
            print("Dropbox upload disabled")
        else:
            print(classify(tail))
    else:
        print(report())
