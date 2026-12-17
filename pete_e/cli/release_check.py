"""Deployment-only schedule comparison. Never called by the HTTP application."""

import os
import subprocess
import sys
import tempfile
import time

from pete_e.infrastructure import cron_manager, release_evidence


def compare() -> str:
    expected = cron_manager.build_crontab_from_csv()
    if not expected:
        return "unknown"
    installed = subprocess.run(
        ["crontab", "-l"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=5,
        check=False,
    )
    if installed.returncode:
        return "unknown"
    return "match" if installed.stdout == expected.encode("utf-8") else "mismatch"


def record(sha: str) -> bool:
    build = release_evidence.RUNNING_BUILD
    if not build or sha != build.sha:
        return False
    try:
        outcome = compare()
    except (OSError, ValueError, subprocess.SubprocessError):
        outcome = "unknown"
    path = release_evidence.receipt_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        stream.write(
            f"{sha} {build.stamped} {int(time.time())} {outcome}\n".encode("ascii")
        )
    os.replace(stream.name, path)
    return outcome == "match"


if __name__ == "__main__":
    try:
        ok = len(sys.argv) == 2 and record(sys.argv[1])
    except Exception:
        # No filesystem details, crontab or exception text in deploy output.
        ok = False
    sys.exit(0 if ok else 1)
