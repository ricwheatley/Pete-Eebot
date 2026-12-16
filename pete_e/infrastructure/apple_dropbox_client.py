# pete_e/infrastructure/apple_dropbox_client.py

from datetime import datetime, timezone
from typing import Dict, List, Tuple

import dropbox
from dropbox.exceptions import AuthError, DropboxException
from dropbox.files import FileMetadata, ListFolderResult
from pete_e.infrastructure.dropbox_identity import (
    account_identity,
    source_folder_id,
    scoped_session,
    READ_SCOPES,
    InsufficientScope,
)
from pete_e.infrastructure import log_utils
from pete_e.infrastructure.connection_credentials import connection_operation
from pete_e.domain.provider_connection import ConnectionUnavailable


class AppleDropboxClient:
    """A robust client for finding and downloading HealthAutoExport files from Dropbox."""

    def __init__(
        self, request_timeout: float = 30.0, *, connection_access=None, credentials=None
    ):
        """Initialises the client and authenticates with Dropbox."""

        if connection_access is None or not credentials:
            raise ConnectionUnavailable("An authorised Dropbox connection is required")
        self._connection_access = connection_access
        self.binding = connection_access.binding
        self.health_metrics_path = self.binding.health_folder
        self.workouts_path = self.binding.workouts_folder
        self._request_timeout = request_timeout
        self._folder_cursors: Dict[str, str] = {}
        self._folder_latest_sync: Dict[str, datetime] = {}
        self.dbx = self._open(credentials)
        self._credentials = credentials

    def _open(self, credentials):
        if not all(
            isinstance(credentials.get(k), str) and credentials[k].strip()
            for k in ("app_key", "app_secret", "refresh_token")
        ):
            raise ConnectionUnavailable("Incomplete Dropbox credentials")
        try:
            client = dropbox.Dropbox(
                scope=READ_SCOPES,
                session=scoped_session(READ_SCOPES),
                app_key=credentials["app_key"],
                app_secret=credentials["app_secret"],
                oauth2_refresh_token=credentials["refresh_token"],
                timeout=self._request_timeout,
            )
            self._verify_account(client)
            rooted = client.with_path_root(
                dropbox.common.PathRoot.root(self.binding.namespace_id)
            )
            self._verify_folders(rooted)
            return rooted
        except ConnectionUnavailable:
            raise
        except InsufficientScope:
            raise ConnectionUnavailable("Dropbox permission missing") from None
        except AuthError as exc:
            raise ConnectionUnavailable(
                "Dropbox permission missing"
                if "missing_scope" in str(exc) or "invalid_scope" in str(exc)
                else "Dropbox credentials revoked or invalid"
            ) from None
        except Exception:
            raise ConnectionUnavailable(
                "Dropbox account or folder verification failed"
            ) from None

    def _verify_account(self, client):
        if account_identity(client.users_get_current_account()) != (
            self.binding.account_id,
            self.binding.namespace_id,
        ):
            raise ConnectionUnavailable("Dropbox account or namespace mismatch")

    def _check_source(self):
        if not self.binding:
            return
        credentials = self._connection_access.read_tokens()
        if credentials != self._credentials:
            replacement = self._open(credentials)
            self.dbx.close()
            self.dbx = replacement
            self._credentials = credentials
        else:
            self._verify_account(self.dbx)
            self._verify_folders(self.dbx)

    def _verify_folders(self, client):
        for path, expected in (
            (self.binding.health_folder, self.binding.health_folder_id),
            (self.binding.workouts_folder, self.binding.workouts_folder_id),
        ):
            folder = client.files_get_metadata(path)
            try:
                actual = source_folder_id(folder, path)
            except ValueError:
                actual = None
            if not actual or actual != expected:
                raise ConnectionUnavailable(
                    "Dropbox source folder changed or became shared"
                )

    def _get_all_files(self, folder_path: str) -> List[FileMetadata]:
        """Handles Dropbox API pagination to fetch all files from the specified folder."""
        all_entries = []
        try:
            result: ListFolderResult = self.dbx.files_list_folder(
                folder_path, recursive=False
            )
            while True:
                all_entries.extend(
                    entry for entry in result.entries if isinstance(entry, FileMetadata)
                )
                if not result.has_more:
                    break
                result = self.dbx.files_list_folder_continue(result.cursor)

            # Store the final cursor so that future calls can request only
            # incremental changes.
            self._folder_cursors[folder_path] = result.cursor
            return all_entries
        except dropbox.exceptions.ApiError:
            log_utils.log_message(
                "Dropbox listing failed",
                "ERROR",
            )
            raise IOError("Could not list files in Dropbox folder") from None

    @connection_operation
    def find_new_export_files(
        self, folder_path: str, since_datetime: datetime
    ) -> List[Tuple[datetime, str]]:
        """
        Finds all export files in a folder that have been modified after a given datetime.
        Returns a list of (modification_time, file_path) sorted chronologically.
        """
        log_utils.log_message(
            f"Searching for new files since {since_datetime.isoformat()} in '{folder_path}'",
            "INFO",
        )

        self._check_source()
        if self.binding and folder_path not in (
            self.binding.health_folder,
            self.binding.workouts_folder,
        ):
            raise ConnectionUnavailable("Dropbox folder is outside the bound source")
        all_files: List[FileMetadata]
        cursor = self._folder_cursors.get(folder_path)
        last_sync_time = self._folder_latest_sync.get(folder_path)

        use_incremental = (
            self.binding is None
            and cursor is not None
            and last_sync_time is not None
            and since_datetime >= last_sync_time
        )

        if use_incremental:
            try:
                all_files = []
                result: ListFolderResult = self.dbx.files_list_folder_continue(cursor)
                while True:
                    all_files.extend(
                        entry
                        for entry in result.entries
                        if isinstance(entry, FileMetadata)
                    )
                    if not result.has_more:
                        break
                    result = self.dbx.files_list_folder_continue(result.cursor)

                # Update cursor for subsequent incremental listings.
                self._folder_cursors[folder_path] = result.cursor
            except DropboxException as e:
                log_utils.log_message(
                    (
                        f"Incremental Dropbox listing for '{folder_path}' failed ({e}); "
                        "falling back to full scan."
                    ),
                    "WARN",
                )
                all_files = self._get_all_files(folder_path)
        else:
            all_files = self._get_all_files(folder_path)

        new_files: List[Tuple[datetime, str]] = []
        latest_seen = since_datetime
        for entry in all_files:
            modified_time = entry.client_modified

            if modified_time.tzinfo is None:
                modified_time = modified_time.replace(tzinfo=timezone.utc)

            if modified_time > latest_seen:
                latest_seen = modified_time

            is_export_file = entry.name.startswith(
                "HealthAutoExport"
            ) and entry.name.lower().endswith((".json", ".zip"))

            if is_export_file and modified_time > since_datetime:
                new_files.append((modified_time, entry.path_display))

        # Track the most recent timestamp processed so that subsequent calls can
        # rely on incremental updates.
        self._folder_latest_sync[folder_path] = latest_seen

        new_files.sort(key=lambda item: item[0])

        log_utils.log_message(
            f"Found {len(new_files)} new files in '{folder_path}'.",
            "INFO",
        )
        return new_files

    @connection_operation
    def download_as_bytes(self, dropbox_path: str) -> bytes:
        """Downloads the specified file and returns its content as bytes."""
        self._check_source()
        if self.binding and not any(
            dropbox_path.lower().startswith(p + "/")
            and "/" not in dropbox_path[len(p) + 1 :]
            for p in (self.binding.health_folder, self.binding.workouts_folder)
        ):
            raise ConnectionUnavailable("Dropbox download is outside the bound source")
        log_utils.log_message(f"Downloading {dropbox_path} from Dropbox...", "INFO")
        try:
            _, res = self.dbx.files_download(dropbox_path)
            log_utils.log_message("Download successful.", "INFO")
            return res.content
        except dropbox.exceptions.ApiError:
            log_utils.log_message("Dropbox download failed", "ERROR")
            raise IOError("Could not download file from Dropbox") from None

    @connection_operation
    def ping(self) -> str:
        """Returns a brief identifier for the authorised Dropbox account."""
        self._check_source()
        return f"Apple Health verified · connection {self.binding.id} · {self.binding.account_id}"

    @connection_operation
    def find_new_files_since(
        self, folder_path: str, since_datetime: datetime
    ) -> List[Tuple[datetime, str]]:
        """Finds all export files in a folder modified after a given datetime."""
        log_utils.log_message(
            f"Searching for new files since {since_datetime} in '{folder_path}'",
            "INFO",
        )
        if self.binding:
            return self.find_new_export_files(folder_path, since_datetime)
        all_files = self._get_all_files(folder_path)

        new_files = []
        for entry in all_files:
            is_export_file = entry.name.startswith(
                "HealthAutoExport"
            ) and entry.name.lower().endswith((".json", ".zip"))

            if is_export_file and entry.client_modified > since_datetime:
                new_files.append((entry.client_modified, entry.path_display))

        # Sort files by modification date to process them in the correct order
        new_files.sort(key=lambda item: item[0])
        return new_files
