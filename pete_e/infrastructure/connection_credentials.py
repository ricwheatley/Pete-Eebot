"""Protected atomic credential files, namespaced by immutable connection UUID."""

from contextlib import contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import tempfile
from functools import wraps

from pete_e.domain.provider_connection import ConnectionUnavailable


def connection_operation(method):
    """Serialize scoped operations and redact external exception/secret material."""

    @wraps(method)
    def run(self, *args, **kwargs):
        access = getattr(self, "_connection_access", None)
        if access is None:
            return method(self, *args, **kwargs)
        with access.lease():
            try:
                return method(self, *args, **kwargs)
            except ConnectionUnavailable:
                raise
            except Exception:
                if getattr(
                    getattr(self, "_token_state", None), "requires_reauth", False
                ):
                    raise ConnectionUnavailable(
                        "Withings authentication expired; reconnect this connection"
                    ) from None
                raise ConnectionUnavailable(
                    "Bound provider operation failed; retry the same connection"
                ) from None

    return run


class ConnectionCredentials:
    def __init__(self, root):
        self.root = Path(root).expanduser().resolve()

    @staticmethod
    def _check_fields(binding, credentials):
        if binding.provider == "jefit" and (
            set(credentials) != {"pat"}
            or not isinstance(credentials["pat"], str)
            or not credentials["pat"]
        ):
            raise ConnectionUnavailable("Only a JEFIT PAT is supported")

    def read(self, binding):
        try:
            path = self.root / f"{binding.id}.json"
            if os.name != "nt" and path.stat().st_mode & 0o077:
                raise ValueError("Unsafe credential permissions")
            payload = json.loads(path.read_text(encoding="utf-8"))
            if payload["identity"] != binding.identity() or not isinstance(
                payload["credentials"], dict
            ):
                raise ValueError("Identity mismatch")
            self._check_fields(binding, payload["credentials"])
            return payload["credentials"]
        except Exception:
            raise ConnectionUnavailable(
                "Connection credentials are missing, invalid or inaccessible"
            ) from None

    def write(self, binding, credentials):
        self._check_fields(binding, credentials)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = self.root / f"{binding.id}.json"
        fd, temporary = tempfile.mkstemp(prefix=f".{binding.id}.", dir=self.root)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(
                    {"identity": binding.identity(), "credentials": credentials}, handle
                )
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        except Exception:
            raise ConnectionUnavailable(
                "Could not persist connection credentials"
            ) from None
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)


class ConnectionAccess:
    """Pin one source; share its DB lease across nested token and ingest calls."""

    def __init__(self, binding, repository, credentials):
        self.binding = binding
        self.repository = repository
        self.credentials = credentials
        self._held = ContextVar(f"connection_lease_{binding.id}", default=False)

    @contextmanager
    def lease(self):
        if self._held.get():
            yield
            return
        with self.repository.lease(self.binding):
            token = self._held.set(True)
            try:
                yield
            finally:
                self._held.reset(token)

    def read_tokens(self):
        with self.lease():
            return self.credentials.read(self.binding)

    def save_tokens(self, tokens):
        with self.lease():
            previous = self.credentials.read(self.binding)
            if str(tokens.get("userid", "")) != self.binding.account_id:
                raise ConnectionUnavailable("Withings token account identity mismatch")
            self.credentials.write(self.binding, {**previous, **tokens})
