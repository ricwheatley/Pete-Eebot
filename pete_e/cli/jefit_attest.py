"""Standalone Linux attestor. Install a reviewed root-owned copy outside the checkout."""

from datetime import datetime, timezone
from getpass import getpass, GetPassWarning
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import resource
import stat
import sys
from uuid import uuid4
import warnings

DIRECTORY = Path("/etc/pete-e/jefit-proofs")


def issue(directory, pat, account, expiry):
    if (
        not re.fullmatch("[1-9][0-9]*", account)
        or not re.fullmatch(r"[a-zA-Z0-9._~+/-]+=*", pat)
        or expiry <= datetime.now(timezone.utc)
    ):
        raise ValueError
    for parent in (directory.parent, directory):
        info = parent.lstat()
        if info.st_uid != 0 or not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o027:
            raise ValueError
    version = uuid4()
    path = directory / (sha256(pat.encode()).hexdigest() + ".json")
    with os.fdopen(
        os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w"
    ) as stream:
        json.dump(
            dict(
                version=str(version),
                account_id=account,
                scope="read-only",
                elite=True,
                expires_at=expiry.isoformat(),
            ),
            stream,
        )
        stream.flush()
        os.fsync(stream.fileno())
        os.fchown(stream.fileno(), 0, info.st_gid)
        os.fchmod(stream.fileno(), 0o640)
    return version


def main():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    warnings.simplefilter("error", GetPassWarning)
    if (
        os.geteuid() != 0
        or len(sys.argv) != 1
        or not all(s.isatty() for s in (sys.stdin, sys.stdout, sys.stderr))
    ):
        raise ValueError
    account = getpass("Numeric account from independent records: ")
    expiry = datetime.fromisoformat(input("Proof expiry (ISO timestamp with offset): "))
    pat = getpass("Fresh PAT from the provider's read-only issuance process: ")
    if (
        input(
            "Verified exact PAT scope, account and Elite independently? Type VERIFIED READ ONLY: "
        )
        != "VERIFIED READ ONLY"
    ):
        raise ValueError
    print("Proof version", issue(DIRECTORY, pat, account, expiry))


if __name__ == "__main__":
    try:
        main()
    except (Exception, KeyboardInterrupt):
        sys.exit("Proof unavailable. Reconcile privately before retrying.")
