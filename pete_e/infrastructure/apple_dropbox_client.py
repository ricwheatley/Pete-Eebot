# pete_e/infrastructure/apple_dropbox_client.py

from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

import dropbox
from dropbox.exceptions import AuthError, DropboxException
from dropbox.files import FileMetadata, ListFolderResult
from pete_e.config.config import settings
from pete_e.infrastructure import log_utils
from pete_e.infrastructure.connection_credentials import connection_operation
from pete_e.domain.provider_connection import ConnectionUnavailable

# British English comments and docstrings.


def _secret_to_str(value: object) -> str:
    """Reveal a configured secret only for the immediate Dropbox SDK call."""

    getter = getattr(value, "get_secret_value", None)
    if callable(getter):
        return str(getter())
    return "" if value is None else str(value)


class AppleDropboxClient:
    """A robust client for finding and downloading HealthAutoExport files from Dropbox."""

    def __init__(self, request_timeout: float = 30.0, *, connection_access=None, credentials=None):
        """Initialises the client and authenticates with Dropbox."""

        self._connection_access = connection_access
        self.binding = connection_access.binding if connection_access else None
        app_key = credentials.get("app_key") if credentials is not None else _secret_to_str(settings.DROPBOX_APP_KEY)
        app_secret = credentials.get("app_secret") if credentials is not None else _secret_to_str(settings.DROPBOX_APP_SECRET)
        refresh_token = credentials.get("refresh_token") if credentials is not None else _secret_to_str(settings.DROPBOX_REFRESH_TOKEN)
        if not all([app_key, app_secret, refresh_token]):
            raise ValueError("Dropbox app key, secret, and refresh token must be set in config.")

        health_path = self.binding.health_folder if self.binding else settings.DROPBOX_HEALTH_METRICS_DIR.strip()
        workouts_path = self.binding.workouts_folder if self.binding else settings.DROPBOX_WORKOUTS_DIR.strip()

        if not health_path:
            raise ValueError("DROPBOX_HEALTH_METRICS_DIR environment variable is not set.")
        if not workouts_path:
            raise ValueError("DROPBOX_WORKOUTS_DIR environment variable is not set.")

        self.health_metrics_path = health_path if health_path.startswith('/') else f"/{health_path}"
        self.workouts_path = workouts_path if workouts_path.startswith('/') else f"/{workouts_path}"

        self._credentials = credentials
        self._request_timeout = request_timeout
        self._account_display_name: Optional[str] = None
        # Track Dropbox cursors and the latest modification timestamp we have
        # seen per folder.  This allows incremental listings without re-reading
        # entire directories on subsequent syncs.
        self._folder_cursors: Dict[str, str] = {}
        self._folder_latest_sync: Dict[str, datetime] = {}

        try:
            self.dbx = dropbox.Dropbox(
                app_key=app_key,
                app_secret=app_secret,
                oauth2_refresh_token=refresh_token,
                timeout=self._request_timeout,
            )
            account = self.dbx.users_get_current_account()
            if self.binding and (str(account.account_id), str(account.root_info.root_namespace_id)) != (self.binding.account_id, self.binding.namespace_id):
                raise ConnectionUnavailable("Dropbox account or namespace mismatch")
            name = getattr(getattr(account, "name", None), "display_name", None)
            if not name:
                name = getattr(account, "email", None)
            self._account_display_name = name
            if self.binding:
                self.dbx = self.dbx.with_path_root(dropbox.common.PathRoot.root(self.binding.namespace_id))
            log_utils.log_message("Successfully connected to Dropbox.", "INFO")
        except AuthError as e:
            log_utils.log_message(f"Dropbox authentication failed: {e}", "ERROR")
            raise ValueError("Invalid Dropbox credentials or refresh token.")

    def _check_source(self):
        if not self.binding:
            return
        from pete_e.application.provider_connections import ProviderConnectionService
        credentials = self._connection_access.read_tokens()
        if credentials != self._credentials:
            if ProviderConnectionService._dropbox_identity(credentials) != (self.binding.account_id, self.binding.namespace_id):
                raise ConnectionUnavailable("Dropbox account or namespace mismatch")
            self.dbx.close()
            self.dbx = dropbox.Dropbox(app_key=credentials["app_key"], app_secret=credentials["app_secret"],
                                       oauth2_refresh_token=credentials["refresh_token"], timeout=self._request_timeout).with_path_root(
                                           dropbox.common.PathRoot.root(self.binding.namespace_id))
            self._credentials = credentials
        for path, expected in ((self.binding.health_folder, self.binding.health_folder_id),
                               (self.binding.workouts_folder, self.binding.workouts_folder_id)):
            folder = self.dbx.files_get_metadata(path)
            if not isinstance(folder, dropbox.files.FolderMetadata) or folder.id != expected or folder.sharing_info is not None:
                raise ConnectionUnavailable("Dropbox source folder changed or became shared")

    def _get_all_files(self, folder_path: str) -> List[FileMetadata]:
        """Handles Dropbox API pagination to fetch all files from the specified folder."""
        all_entries = []
        try:
            result: ListFolderResult = self.dbx.files_list_folder(folder_path, recursive=False)
            while True:
                all_entries.extend(
                    entry
                    for entry in result.entries
                    if isinstance(entry, FileMetadata)
                )
                if not result.has_more:
                    break
                result = self.dbx.files_list_folder_continue(result.cursor)

            # Store the final cursor so that future calls can request only
            # incremental changes.
            self._folder_cursors[folder_path] = result.cursor
            return all_entries
        except dropbox.exceptions.ApiError as e:
            log_utils.log_message(
                f"Error listing Dropbox folder '{folder_path}': {e}",
                "ERROR",
            )
            raise IOError(f"Could not list files in Dropbox folder: {e}") from e

    @connection_operation
    def find_new_export_files(self, folder_path: str, since_datetime: datetime) -> List[Tuple[datetime, str]]:
        """
        Finds all export files in a folder that have been modified after a given datetime.
        Returns a list of (modification_time, file_path) sorted chronologically.
        """
        log_utils.log_message(
            f"Searching for new files since {since_datetime.isoformat()} in '{folder_path}'",
            "INFO",
        )

        self._check_source()
        if self.binding and folder_path not in (self.binding.health_folder, self.binding.workouts_folder):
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

            is_export_file = entry.name.startswith("HealthAutoExport") and entry.name.lower().endswith((".json", ".zip"))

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
        if self.binding and not any(dropbox_path.lower().startswith(p + "/") and "/" not in dropbox_path[len(p)+1:] for p in (self.binding.health_folder, self.binding.workouts_folder)):
            raise ConnectionUnavailable("Dropbox download is outside the bound source")
        log_utils.log_message(f"Downloading {dropbox_path} from Dropbox...", "INFO")
        try:
            _, res = self.dbx.files_download(dropbox_path)
            log_utils.log_message("Download successful.", "INFO")
            return res.content
        except dropbox.exceptions.ApiError as e:
            log_utils.log_message(f"Failed to download {dropbox_path}: {e}", "ERROR")
            raise IOError(f"Could not download file from Dropbox: {e}") from e
        
    @connection_operation
    def ping(self) -> str:
        """Returns a brief identifier for the authorised Dropbox account."""
        self._check_source()
        if self._account_display_name:
            return self._account_display_name
        try:
            account = self.dbx.users_get_current_account()
        except DropboxException as e:
            log_utils.log_message(f"Dropbox ping failed: {e}", "ERROR")
            raise IOError(f"Dropbox ping failed: {e}") from e
        name = getattr(getattr(account, "name", None), "display_name", None) or getattr(account, "email", None) or account.account_id
        self._account_display_name = name
        return name

    @connection_operation
    def find_new_files_since(self, folder_path: str, since_datetime: datetime) -> List[Tuple[datetime, str]]:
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
            is_export_file = entry.name.startswith("HealthAutoExport") and entry.name.lower().endswith((".json", ".zip"))
            
            if is_export_file and entry.client_modified > since_datetime:
                new_files.append((entry.client_modified, entry.path_display))
        
        # Sort files by modification date to process them in the correct order
        new_files.sort(key=lambda item: item[0])
        return new_files






