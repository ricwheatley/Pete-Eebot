#!/usr/bin/env python3
"""Upload encrypted backup artifacts to Dropbox."""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

import dropbox
from dropbox.exceptions import ApiError
from dropbox.files import CommitInfo, UploadSessionCursor, WriteMode
from dotenv import load_dotenv

from pete_e.infrastructure import backup_retention as retention

CHUNK_SIZE = 8 * 1024 * 1024
SMALL_UPLOAD_LIMIT = 150 * 1024 * 1024


def find_env_path() -> Path:
    explicit_path = os.environ.get("ENV_FILE") or os.environ.get("PETEEEBOT_ENV_FILE")
    if explicit_path:
        return Path(explicit_path).expanduser()

    script_path = Path(__file__).resolve()
    for directory in (script_path.parent, *script_path.parents):
        env_path = directory / ".env"
        if env_path.exists():
            return env_path
    raise FileNotFoundError(
        "No .env file found beside the script or its parent directories."
    )


def load_env_if_available() -> None:
    try:
        env_path = find_env_path()
    except FileNotFoundError:
        return
    if env_path.exists():
        load_dotenv(dotenv_path=env_path)


def dropbox_join(base_dir: str, filename: str) -> str:
    base = "/" + base_dir.strip("/")
    return f"{base}/{filename}" if base != "/" else f"/{filename}"


def latest_filename(filename: str) -> str:
    match = re.match(
        r"^(postgres|env|withings_tokens|secret)_\d{8}T\d{6}Z\.enc$", filename
    )
    if not match:
        return filename
    return f"{match.group(1)}_latest.enc"


def existing(dbx, path):
    """Only an explicit not_found permits creation."""
    try:
        return dbx.files_get_metadata(path, include_has_explicit_shared_members=True)
    except ApiError as exc:
        if exc.error.is_path() and exc.error.get_path().is_not_found():
            return None
        raise


def child_id(child, path):
    if (
        not isinstance(child, dropbox.files.FolderMetadata)
        or not child.id
        or not retention.private(child)
        or child.path_lower != path.lower()
    ):
        raise retention.Rejected("Unsafe backup subfolder.")
    return child.id


def latest_mode(dbx, path):
    current = existing(dbx, path)
    if current is None:
        return WriteMode.add
    if (
        not isinstance(current, dropbox.files.FileMetadata)
        or not current.rev
        or not retention.private(current)
        or current.path_lower != path.lower()
    ):
        raise retention.Rejected("Unsafe latest backup file.")
    return WriteMode.update(current.rev)


def upload_file(dbx, local_path: Path, dropbox_path: str, *, mode, parent_id):
    parent = dropbox_path.rsplit("/", 1)[0]

    def check_target():
        if child_id(existing(dbx, parent), parent) != parent_id:
            raise retention.Rejected("Backup subfolder changed.")
        if mode.is_update() and latest_mode(dbx, dropbox_path) != mode:
            raise retention.Rejected("Latest backup changed.")

    check_target()
    size = local_path.stat().st_size
    with local_path.open("rb") as handle:
        if size <= SMALL_UPLOAD_LIMIT:
            return dbx.files_upload(
                handle.read(),
                dropbox_path,
                mode=mode,
                parent_id=parent_id,
                strict_conflict=True,
                mute=True,
            )

        session = dbx.files_upload_session_start(
            handle.read(CHUNK_SIZE), path=dropbox_path, parent_id=parent_id
        )
        cursor = UploadSessionCursor(
            session_id=session.session_id, offset=handle.tell()
        )
        commit = CommitInfo(
            path=dropbox_path, mode=mode, strict_conflict=True, mute=True
        )

        while handle.tell() < size:
            remaining = size - handle.tell()
            if remaining <= CHUNK_SIZE:
                check_target()
                return dbx.files_upload_session_finish(
                    handle.read(CHUNK_SIZE), cursor, commit, parent_id=parent_id
                )
            else:
                dbx.files_upload_session_append_v2(
                    handle.read(CHUNK_SIZE),
                    cursor,
                    path=dropbox_path,
                    parent_id=parent_id,
                )
                cursor.offset = handle.tell()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Upload backup files to Dropbox.")
    parser.add_argument(
        "--target-dir", required=True, help="Timestamped Dropbox backup folder."
    )
    parser.add_argument(
        "--latest-dir", help="Dropbox folder to overwrite with the latest backup files."
    )
    parser.add_argument(
        "files", nargs="+", type=Path, help="Local encrypted files to upload."
    )
    args = parser.parse_args(argv)

    load_env_if_available()

    try:
        inherited = os.path.samestat(
            os.fstat(8), (retention.backup_root() / ".backup.lock").stat()
        )
    except OSError:
        inherited = False
    if inherited:
        import fcntl

        fcntl.flock(8, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return upload(args)
    with retention.locked():
        return upload(args)


def upload(args):
    dbx = retention.client()
    stamp = args.target_dir.rsplit("/", 1)[-1]
    if (
        args.target_dir != f"{retention.folder()}/{stamp}"
        or args.latest_dir != f"{retention.folder()}/latest"
    ):
        raise ValueError("Unexpected backup destination")
    for path in args.files:
        match = retention.NAME.fullmatch(path.name)
        if not match or match[2] != stamp or not path.is_file() or path.is_symlink():
            raise ValueError("Invalid backup artifact")
    if not {"postgres_" + stamp + ".enc", "env_" + stamp + ".enc"} <= {
        p.name for p in args.files
    }:
        raise ValueError("Incomplete backup")
    if len({p.name for p in args.files}) != len(args.files) or any(
        not p.stat().st_size for p in args.files
    ):
        raise ValueError("Empty or duplicate backup artifact")
    # Inspect both branches before the first mutation. Never reuse a timestamp.
    if existing(dbx, args.target_dir) is not None:
        raise retention.Rejected("Timestamped backup already exists.")
    previous = existing(dbx, args.latest_dir)
    latest_id = child_id(previous, args.latest_dir) if previous is not None else None
    modes = {
        path.name: latest_mode(
            dbx, dropbox_join(args.latest_dir, latest_filename(path.name))
        )
        if latest_id
        else WriteMode.add
        for path in args.files
    }
    uploaded = {}
    commits = {}
    parents = {}

    def verify_batch():
        # Re-read the committed objects, not just the upload responses. The
        # timestamp set must still be intact before latest and before pruning.
        for remote, expected in commits.items():
            current = existing(dbx, remote)
            if (
                not isinstance(current, dropbox.files.FileMetadata)
                or not retention.private(current)
                or current.path_lower != remote.lower()
                or (current.id, current.rev, current.content_hash, current.size)
                != expected
            ):
                raise retention.Rejected("Committed Dropbox backup changed.")
        for directory, expected in parents.items():
            if child_id(existing(dbx, directory), directory) != expected:
                raise retention.Rejected("Dropbox backup subfolder changed.")

    # Finish the full immutable set before updating the convenience copies.
    for latest, directory in ((False, args.target_dir), (True, args.latest_dir)):
        parent_id = latest_id if latest else None
        if not parent_id:
            child = dbx.files_create_folder_v2(directory).metadata
            parent_id = child_id(child, directory)
        if parent_id in parents.values() or (not latest and parent_id == latest_id):
            raise retention.Rejected("Ambiguous Dropbox backup folders.")
        parents[directory] = parent_id
        for path in args.files:
            name = latest_filename(path.name) if latest else path.name
            remote = dropbox_join(directory, name)
            metadata = upload_file(
                dbx,
                path,
                remote,
                mode=modes[path.name] if latest else WriteMode.add,
                parent_id=parent_id,
            )
            if (
                not metadata.id
                or not metadata.rev
                or not retention.private(metadata)
                or metadata.size != path.stat().st_size
                or metadata.content_hash != retention.content_hash(path)
                or metadata.path_lower != remote.lower()
            ):
                raise ValueError("Dropbox verification failed")
            commits[remote] = (
                metadata.id,
                metadata.rev,
                metadata.content_hash,
                metadata.size,
            )
            if not latest:
                uploaded[path.name] = metadata.rev
        verify_batch()
    try:
        retention.after_upload(
            dbx,
            stamp,
            uploaded,
            os.getenv("PETE_BACKUP_KIND", "scheduled"),
            parent_id=parents[args.target_dir],
        )
    except Exception:
        retention.notify(
            "Pete backup verified · Dropbox retention incomplete. Review Maintenance before retrying."
        )
        print("WARNING: Dropbox retention incomplete.", file=sys.stderr)
        return 23
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        reason = (
            "insufficient_space"
            if "insufficient_space" in str(error)
            else str(retention.failure(error))
        )
        print(f"Dropbox backup failed: {reason}", file=sys.stderr)
        sys.exit(1)
