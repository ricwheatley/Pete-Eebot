"""One owner-pinned destination. Use Dropbox's default API root, including App Folder."""

from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from uuid import UUID

import dropbox
from dropbox.files import FolderMetadata

from pete_e.infrastructure.backup_report import backup_root
from pete_e.infrastructure.dropbox_identity import (
    account_identity,
    folder_id,
    private as private,
    scoped_session,
    READ_SCOPES,
    InsufficientScope,
)

SCOPES = [*READ_SCOPES, "files.content.write"]
MODES = ("app-folder", "full-dropbox")


class Rejected(Exception):
    """Only fixed, non-sensitive messages may be passed to the console."""


@contextmanager
def locked():
    root = backup_root()
    info = root.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_mode & 0o077
        or info.st_uid != os.geteuid()
    ):
        raise Rejected("A private, service-owned backup directory is required.")
    with os.fdopen(
        os.open(root / ".backup.lock", os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600),
        "a",
    ) as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Rejected(
                "A backup or review is already running. Try again shortly."
            ) from None
        yield


def folder():
    root = os.getenv("DROPBOX_BACKUP_DIR", "/Pete-Eebot Backups").rstrip("/")
    if not root.startswith("/") or any(
        p in ("", ".", "..") for p in root.split("/")[1:]
    ):
        raise Rejected("Invalid Dropbox backup directory.")
    return root


def fingerprint(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def protected_json(path):
    with os.fdopen(
        os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    ) as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_mode & 0o077
            or info.st_uid != os.geteuid()
        ):
            raise Rejected("Unsafe Dropbox file permissions.")
        return json.load(stream)


def atomic(path, data):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as out:
        temp = Path(out.name)
        try:
            json.dump(data, out)
            out.flush()
            os.fsync(out.fileno())
            out.close()
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def manifest():
    return backup_root() / ".dropbox-destination.json"


def destination():
    try:
        identity = protected_json(manifest())
        if (
            fingerprint(identity) != os.getenv("DROPBOX_BACKUP_PIN")
            or identity["path"] != folder().lower()
        ):
            raise Rejected("Dropbox destination pin or folder mismatch.")
        return identity
    except FileNotFoundError:
        raise Rejected("Dropbox backup destination unenrolled.") from None
    except (ValueError, OSError, KeyError, TypeError):
        raise Rejected("Dropbox destination unreadable.") from None


def credential_path(identity):
    return backup_root() / f".dropbox-{UUID(identity['id'])}.json"


def failure(exc):
    if isinstance(exc, Rejected):
        return exc
    if isinstance(exc, InsufficientScope) or any(
        code in str(exc)
        for code in (
            "missing_scope",
            "invalid_scope",
            "insufficient_permissions",
            "no_write_permission",
        )
    ):
        return Rejected("Dropbox API permissions insufficient.")
    if isinstance(exc, dropbox.exceptions.AuthError) or "invalid_grant" in str(exc):
        return Rejected("Dropbox credentials revoked or invalid.")
    return Rejected("Dropbox verification failed or destination inaccessible.")


def identify(dbx, local_id, mode, app, expected=None):
    account = dbx.users_get_current_account()
    try:
        account_id, namespace = account_identity(account)
        home = account.root_info.home_namespace_id
        if not isinstance(home, str) or not re.fullmatch("[0-9]+", home):
            raise ValueError()
    except (ValueError, AttributeError):
        raise Rejected("Dropbox account or namespace invalid.") from None
    if expected:
        if account_id != expected["account"]:
            raise Rejected("Dropbox account mismatch.")
        if (namespace, home) != (expected["namespace"], expected["home"]):
            raise Rejected("Dropbox namespace mismatch.")
    base = dbx.files_get_metadata(folder())
    if (
        not isinstance(base, FolderMetadata)
        or not private(base)
        or base.path_lower != folder().lower()
        or (base.path_display or "").lower() != base.path_lower
    ):
        raise Rejected("Dropbox backup folder mismatch or shared.")
    actual = dict(
        id=str(UUID(local_id)),
        account=account_id,
        namespace=namespace,
        home=home,
        rooting="sdk-default",
        access=mode,
        app=app,
        folder=folder_id(base),
        path=base.path_lower,
    )
    if expected and expected != actual:
        raise Rejected("Dropbox backup folder or application mismatch.")
    return actual


def connect(credentials, local_id, mode, expected=None):
    try:
        if (
            mode not in MODES
            or set(credentials) != {"app_key", "app_secret", "refresh_token"}
            or not all(isinstance(v, str) and v.strip() for v in credentials.values())
        ):
            raise Rejected("Invalid Dropbox backup credentials or access mode.")
        dbx = dropbox.Dropbox(
            app_key=credentials["app_key"],
            app_secret=credentials["app_secret"],
            oauth2_refresh_token=credentials["refresh_token"],
            timeout=float(os.getenv("DROPBOX_BACKUP_TIMEOUT", "60")),
            # Retries must repeat the identity checks, including on 429 and 5xx.
            max_retries_on_rate_limit=0,
            max_retries_on_error=0,
            scope=SCOPES,
            session=scoped_session(SCOPES),
        )
        # OAuth refresh with an explicit subset fails for an ungranted scope.
        dbx.refresh_access_token(scope=SCOPES)
        identity = identify(
            dbx, local_id, mode, fingerprint(credentials["app_key"]), expected
        )
        return dbx, identity
    except Exception as exc:
        raise failure(exc) from None


@locked()
def install(candidate, *, local_id=None, mode=None, approval=None, rotate=False):
    """Trusted local CLI only. Serialized against backup_db and console operations."""
    credentials = protected_json(candidate)
    if rotate:
        identity = destination()
        connect(credentials, identity["id"], identity["access"], identity)
    else:
        _, identity = connect(credentials, local_id, mode)
        if approval is None:
            return identity
        if (
            approval != fingerprint(identity)
            or manifest().exists()
            or credential_path(identity).exists()
        ):
            raise Rejected("Review changed or destination already enrolled.")
    path = credential_path(identity)
    atomic(path, {"destination": identity, "credentials": credentials})
    if not rotate:
        try:
            atomic(manifest(), identity)
        except Exception:
            path.unlink(missing_ok=True)
            raise
    return identity


def local():
    expected = destination()
    try:
        payload = protected_json(credential_path(expected))
        if payload["destination"] != expected:
            raise Rejected("Dropbox credential destination mismatch.")
        return expected, payload["credentials"]
    except (OSError, KeyError, ValueError, TypeError):
        raise Rejected("Dropbox destination credentials missing or invalid.") from None


def status():
    try:
        identity, _ = local()
        return f"Backup {identity['id']} · {identity['account']} · namespace {identity['namespace']} · folder {identity['folder']} · credentials present, unverified"
    except Rejected as exc:
        return str(exc)


class Verified:
    """Pin one SDK session and repeat discovery before each mutation."""

    def __init__(self):
        self.identity, credentials = local()
        self._sdk, _ = connect(
            credentials, self.identity["id"], self.identity["access"], self.identity
        )

    def verify(self):
        i = self.identity
        if destination() != i:
            raise Rejected("Dropbox destination changed.")
        try:
            identify(self._sdk, i["id"], i["access"], i["app"], i)
        except Exception as exc:
            raise failure(exc) from None

    def _check_path(self, path, *, allow_root=False):
        self.verify()
        root = self.identity["path"]
        if allow_root and path.lower() == root:
            return
        if not path.lower().startswith(root + "/") or any(
            part in ("", ".", "..") for part in path[1:].split("/")
        ):
            raise Rejected("Outside enrolled Dropbox folder.")

    def files_get_metadata(self, path, **options):
        self._check_path(path, allow_root=True)
        return self._sdk.files_get_metadata(path, **options)

    def files_list_folder(self, path, **options):
        self._check_path(path, allow_root=True)
        return self._sdk.files_list_folder(path, **options)

    def files_list_folder_continue(self, cursor):
        self.verify()
        return self._sdk.files_list_folder_continue(cursor)

    def users_get_space_usage(self):
        self.verify()
        return self._sdk.users_get_space_usage()

    def files_download_to_file(self, local, path, *, rev, parent_id):
        self._check_parent(path, parent_id)
        result = self._sdk.files_download_to_file(local, path, rev=rev)
        self._check_parent(path, parent_id)
        return result

    def _check_parent(self, path, parent_id):
        self._check_path(path)
        parent = path.rsplit("/", 1)[0]
        metadata = self._sdk.files_get_metadata(
            parent, include_has_explicit_shared_members=True
        )
        if (
            not isinstance(metadata, FolderMetadata)
            or not private(metadata)
            or not parent_id
            or metadata.id != parent_id
            or metadata.path_lower != parent.lower()
        ):
            raise Rejected("Dropbox backup subfolder changed.")
        self.verify()

    def files_delete_v2(self, path, *, parent_rev=None, parent_id=None, authority=None):
        if not parent_rev or not authority:
            raise Rejected("A Dropbox file revision and current approval are required.")
        self._check_parent(path, parent_id)
        authority()
        result = self._sdk.files_delete_v2(path, parent_rev=parent_rev)
        self._check_parent(path, parent_id)
        authority()
        return result

    def files_create_folder_v2(self, path):
        self._check_path(path)
        result = self._sdk.files_create_folder_v2(path)
        self.verify()
        return result

    def files_upload(self, data, path, *, parent_id=None, **options):
        self._check_parent(path, parent_id)
        result = self._sdk.files_upload(data, path, **options)
        self._check_parent(path, parent_id)
        return result

    def files_upload_session_start(self, data, *, path, parent_id):
        self._check_parent(path, parent_id)
        result = self._sdk.files_upload_session_start(data)
        self._check_parent(path, parent_id)
        return result

    def files_upload_session_append_v2(self, data, cursor, *, path, parent_id):
        self._check_parent(path, parent_id)
        result = self._sdk.files_upload_session_append_v2(data, cursor)
        self._check_parent(path, parent_id)
        return result

    def files_upload_session_finish(self, data, cursor, commit, *, parent_id):
        self._check_parent(commit.path, parent_id)
        result = self._sdk.files_upload_session_finish(data, cursor, commit)
        self._check_parent(commit.path, parent_id)
        return result
