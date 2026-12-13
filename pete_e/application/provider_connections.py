"""Explicit operator transition, lifecycle, and source-selected client construction."""

from pathlib import Path
from datetime import timezone
from uuid import NAMESPACE_URL, UUID, uuid5

from pete_e.config import get_env, settings
from pete_e.domain.provider_connection import ConnectionUnavailable, ProviderConnection
from pete_e.infrastructure.connection_credentials import (
    ConnectionAccess,
    ConnectionCredentials,
)
from pete_e.infrastructure.connection_repository import PostgresConnectionRepository
from pete_e.infrastructure.jefit_connection import JefitConnection
from pete_e.infrastructure.wger_url_policy import WgerUrlPolicy


def credential_store():
    return ConnectionCredentials(
        get_env(
            "PETEEEBOT_CONNECTION_SECRETS_DIR",
            str(Path.home() / ".config" / "pete_eebot" / "connections"),
        )
    )


def _secret(value):
    getter = getattr(value, "get_secret_value", None)
    return getter() if callable(getter) else value


def _folder(value):
    path = "/" + str(value).strip().strip("/").lower()
    if path == "/" or any(part in {"", ".", ".."} for part in path[1:].split("/")):
        raise ValueError("A canonical Dropbox source folder is required")
    return path


class ProviderConnectionService:
    def __init__(self, repository=None, credentials=None, *, jefit_probe=None):
        self.jefit_probe = jefit_probe
        self.repository = (
            repository if repository is not None else PostgresConnectionRepository()
        )
        self.credentials = (
            credentials if credentials is not None else credential_store()
        )

    @staticmethod
    def _authorize(principal):
        if principal is None or not principal.can_manage_profiles:
            raise PermissionError(
                "Connection management requires profile management authority"
            )

    def bind_jefit(self, *, principal, profile_id, timezone_name, account_id, pat):
        """Verify before reserving an immutable source. Rebinding never rotates."""
        self._authorize(principal)
        binding = ProviderConnection(
            id=uuid5(NAMESPACE_URL, f"pete-e/jefit//{account_id}"),
            profile_id=profile_id,
            provider="jefit",
            account_id=account_id,
            timezone_name=timezone_name,
            connected=False,
        )
        credentials = {"pat": pat}
        self._validate_credentials(binding, credentials)
        saved = self.repository.register(binding)
        if not saved.connected:
            with self.repository.lease(saved, require_connected=False) as conn:
                # A concurrent bind may have activated or rotated this source.
                active = conn.execute(
                    "SELECT connected FROM provider_connections WHERE id=%s", (saved.id,)
                ).fetchone()[0]
                if not active:
                    self._activate(conn, saved, credentials)
        return self.repository.select("jefit", connection_id=saved.id)

    def bind_configured(
        self,
        *,
        principal,
        provider,
        profile_id,
        timezone_name,
        account_id=None,
        installation_id=None,
        legacy_default=False,
        start_after=None,
    ):
        """Copy the configured source once. Never run during startup or migration."""
        self._authorize(principal)
        if provider == "withings":
            from pete_e.infrastructure.withings_client import (
                configured_withings_token_file,
            )
            import json

            # A missing/old userid requires a new OAuth response; do not guess it.
            try:
                credentials = json.loads(
                    configured_withings_token_file().read_text(encoding="utf-8")
                )
            except Exception:
                raise ConnectionUnavailable(
                    "A Withings OAuth token file with userid is required"
                ) from None
            credentials.update(
                client_id=settings.WITHINGS_CLIENT_ID,
                client_secret=_secret(settings.WITHINGS_CLIENT_SECRET),
            )
            discovered = str(credentials.get("userid") or "")
            if not discovered or (
                account_id is not None and str(account_id) != discovered
            ):
                raise ConnectionUnavailable(
                    "Withings OAuth account identity is missing or mismatched"
                )
            fields = dict(account_id=discovered)
        elif provider == "dropbox":
            credentials = dict(
                app_key=_secret(settings.DROPBOX_APP_KEY),
                app_secret=_secret(settings.DROPBOX_APP_SECRET),
                refresh_token=_secret(settings.DROPBOX_REFRESH_TOKEN),
            )
            discovered, namespace = self._dropbox_identity(credentials)
            if account_id is not None and str(account_id) != discovered:
                raise ConnectionUnavailable("Dropbox account identity mismatch")
            if start_after is None or start_after.tzinfo is None:
                raise ValueError(
                    "Dropbox binding requires an explicit timezone-aware start-after checkpoint"
                )
            health_folder = _folder(settings.DROPBOX_HEALTH_METRICS_DIR)
            workouts_folder = _folder(settings.DROPBOX_WORKOUTS_DIR)
            folder_ids = self._dropbox_folders(
                credentials, namespace, health_folder, workouts_folder
            )
            fields = dict(
                account_id=discovered,
                namespace_id=namespace,
                health_folder_id=folder_ids[0],
                workouts_folder_id=folder_ids[1],
                source_start_at=start_after.astimezone(timezone.utc).isoformat(),
                health_folder=health_folder,
                workouts_folder=workouts_folder,
            )
        elif provider == "wger":
            if not account_id or not str(account_id).isdigit() or not installation_id:
                raise ConnectionUnavailable(
                    "Wger requires an operator-attested numeric account ID and installation UUID"
                )
            fields = dict(
                account_id=str(int(account_id)),
                installation_id=UUID(str(installation_id)),
                server_url=WgerUrlPolicy.from_base(settings.WGER_BASE_URL).api_root,
            )
            credentials = dict(
                api_key=_secret(settings.WGER_API_KEY),
                username=getattr(settings, "WGER_USERNAME", None),
                password=_secret(getattr(settings, "WGER_PASSWORD", None)),
                account_id=fields["account_id"],
                installation_id=str(fields["installation_id"]),
                server_url=fields["server_url"],
            )
        else:
            raise ValueError("Unsupported provider")
        binding = ProviderConnection(
            id=uuid5(
                NAMESPACE_URL,
                f"pete-e/{provider}/{fields.get('server_url', '')}/{fields['account_id']}",
            ),
            profile_id=profile_id,
            provider=provider,
            timezone_name=timezone_name,
            legacy_default=legacy_default,
            connected=False,
            **fields,
        )
        self._validate_credentials(binding, credentials)
        saved = self.repository.register(binding)
        if saved.connected:
            # Idempotent bind must not overwrite already-rotated secrets.
            return saved
        self.rotate(principal=principal, binding=saved, credentials=credentials)
        return self.repository.select(provider, connection_id=saved.id)

    @staticmethod
    def _dropbox_identity(credentials):
        import dropbox

        try:
            with dropbox.Dropbox(
                app_key=credentials["app_key"],
                app_secret=credentials["app_secret"],
                oauth2_refresh_token=credentials["refresh_token"],
                timeout=30,
            ) as client:
                account = client.users_get_current_account()
                return str(account.account_id), str(account.root_info.root_namespace_id)
        except Exception:
            raise ConnectionUnavailable("Dropbox identity discovery failed") from None

    @staticmethod
    def _dropbox_folders(credentials, namespace, health_folder, workouts_folder):
        import dropbox

        try:
            with dropbox.Dropbox(
                app_key=credentials["app_key"],
                app_secret=credentials["app_secret"],
                oauth2_refresh_token=credentials["refresh_token"],
                timeout=30,
            ) as client:
                rooted = client.with_path_root(dropbox.common.PathRoot.root(namespace))
                folders = [
                    rooted.files_get_metadata(p)
                    for p in (health_folder, workouts_folder)
                ]
                if any(
                    not isinstance(f, dropbox.files.FolderMetadata)
                    or f.sharing_info is not None
                    for f in folders
                ):
                    raise ValueError("Shared folders are unsupported")
                return tuple(f.id for f in folders)
        except Exception:
            raise ConnectionUnavailable(
                "Dropbox folders unavailable or shared"
            ) from None

    def _validate_credentials(self, binding, credentials):
        if binding.provider == "jefit":
            if self.jefit_probe is None:
                raise ConnectionUnavailable("JEFIT verification disabled")
            if self.jefit_probe.verify(binding, credentials) != binding.account_id:
                raise ConnectionUnavailable("JEFIT account mismatch")
            return
        if binding.provider == "withings":
            if str(credentials.get("userid", "")) != binding.account_id or not all(
                credentials.get(k)
                for k in ("client_id", "client_secret", "refresh_token")
            ):
                raise ConnectionUnavailable(
                    "Incomplete or mismatched Withings credentials"
                )
        elif binding.provider == "dropbox":
            if self._dropbox_identity(credentials) != (
                binding.account_id,
                binding.namespace_id,
            ):
                raise ConnectionUnavailable("Dropbox account or namespace mismatch")
            if self._dropbox_folders(
                credentials,
                binding.namespace_id,
                binding.health_folder,
                binding.workouts_folder,
            ) != (binding.health_folder_id, binding.workouts_folder_id):
                raise ConnectionUnavailable("Dropbox folder identity mismatch")
        else:
            if any(
                str(credentials.get(k, "")) != str(getattr(binding, k))
                for k in ("account_id", "installation_id", "server_url")
            ):
                raise ConnectionUnavailable(
                    "Wger rotation requires the same attested installation/account identity"
                )
            if not credentials.get("api_key") and not (
                credentials.get("username") and credentials.get("password")
            ):
                raise ConnectionUnavailable("Incomplete Wger credentials")

    def rotate(self, *, principal, binding, credentials):
        self._authorize(principal)
        with self.repository.lease(
            binding, require_connected=False, execution=binding.provider == "jefit"
        ) as conn:
            if binding.provider == "jefit":
                credentials = dict(credentials)
            self._validate_credentials(binding, credentials)
            self._activate(conn, binding, credentials)

    def _activate(self, conn, binding, credentials):
        self.credentials.write(binding, credentials)
        conn.execute(
            "UPDATE provider_connections SET connected=true WHERE id=%s",
            (binding.id,),
        )

    def disconnect(self, *, principal, binding):
        self._authorize(principal)
        self.repository.disconnect(binding)

    def ingest(
        self,
        *,
        principal,
        provider,
        connection_id,
        days=8,
        start_date=None,
        end_date=None,
    ):
        """Trusted explicit-source manual execution; scheduled profile jobs remain in 16."""
        self._authorize(principal)
        if provider == "jefit":
            raise ConnectionUnavailable("JEFIT sync disabled")
        if days < 1:
            raise ValueError("days must be positive")
        client = self.client(provider, connection_id=connection_id)
        from pete_e.infrastructure.postgres_dal import PostgresDal

        dal = PostgresDal(self.repository.pool)
        if provider == "withings":
            from pete_e.domain.daily_sync import DailySyncService

            return DailySyncService(
                repository=dal,
                withings_source=client,
                apple_ingestor=None,
                wger_ingestor=None,
                profile_service=None,
            ).run_withings_only(days=days)
        if provider == "dropbox":
            from pete_e.infrastructure.apple_health_ingestor import (
                AppleHealthDropboxIngestor,
            )

            return AppleHealthDropboxIngestor(dal=dal, client=client).ingest()
        if start_date is None or end_date is None:
            raise ValueError("Wger requires an explicit start and end date")
        from pete_e.application.wger_workout_sync import run_wger_workout_sync
        from pete_e.infrastructure.wger_workout_ingestor import WgerWorkoutLogIngestor

        return run_wger_workout_sync(
            start_date=start_date,
            end_date=end_date,
            repository=dal,
            ingestor=WgerWorkoutLogIngestor(repository=dal, client=client),
        )

    def client(self, provider, *, profile_id=None, connection_id=None, timeout=None):
        binding = self.repository.select(
            provider, profile_id=profile_id, connection_id=connection_id
        )
        access = ConnectionAccess(binding, self.repository, self.credentials)
        # Fail the Wger rollout gate and disconnected/inactive checks before reading secrets.
        with access.lease():
            credentials = access.read_tokens()
            if provider == "jefit":
                return JefitConnection(access, self.jefit_probe)
            if provider == "withings":
                from pete_e.infrastructure.withings_client import WithingsClient

                return WithingsClient(
                    request_timeout=timeout or 30,
                    token_storage=access,
                    connection_access=access,
                    credentials=credentials,
                )
            if provider == "dropbox":
                from pete_e.infrastructure.apple_dropbox_client import (
                    AppleDropboxClient,
                )

                return AppleDropboxClient(
                    request_timeout=timeout or 30,
                    connection_access=access,
                    credentials=credentials,
                )
            from pete_e.infrastructure.wger_client import WgerClient

            return WgerClient(
                timeout=timeout, connection_access=access, credentials=credentials
            )


def bound_client(provider, *, profile_id=None, connection_id=None, timeout=None):
    """Trusted runtime boundary; omitted target selects the durable transition slot."""
    from pete_e.domain.command_target import current_target
    target = current_target()
    if target is not None:
        selected_id = target.connections.get(provider)
        if not selected_id or (profile_id is not None and profile_id != target.profile_id) or (connection_id is not None and str(connection_id) != selected_id):
            raise ConnectionUnavailable("Command has no matching frozen provider source")
        profile_id, connection_id = target.profile_id, selected_id
    return ProviderConnectionService().client(
        provider, profile_id=profile_id, connection_id=connection_id, timeout=timeout
    )
