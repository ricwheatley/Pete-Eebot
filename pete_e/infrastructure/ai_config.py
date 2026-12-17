"""Local, fail-closed configuration. No network or database discovery."""

import os
from pathlib import Path
import stat

from pydantic import SecretStr

from pete_e.domain.ai import Policy


def _read(path: Path, limit: int) -> bytes:
    if not path.is_absolute():
        raise ValueError
    with os.fdopen(
        os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
    ) as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid not in {0, os.geteuid()}
            or info.st_mode & 0o077
            or info.st_nlink != 1
        ):
            raise ValueError
        data = stream.read(limit + 1)
        if len(data) > limit:
            raise ValueError
        return data


def load_policy(path: Path | None) -> tuple[str, Policy | None, SecretStr | None]:
    if path is None:
        return "disabled", None, None
    try:
        policy = Policy.model_validate_json(_read(path, 16384))
    except (OSError, ValueError):
        return "invalid_policy", None, None
    if not policy.enabled:
        return "disabled", None, None
    try:
        raw = _read(path.with_name("openai.key"), 1024).decode("ascii").rstrip("\n")
        if not raw or not raw.isprintable() or " " in raw:
            raise ValueError
    except (OSError, ValueError):
        return "credential_unavailable", None, None
    return "configured", policy, SecretStr(raw)
