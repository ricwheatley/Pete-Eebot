"""Durable source identity. Credentials and profile defaults are not identity."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID
from zoneinfo import ZoneInfo


class ConnectionUnavailable(RuntimeError):
    """A safe failure that must never cause global credential/owner fallback."""


@dataclass(frozen=True)
class ProviderConnection:
    id: UUID
    profile_id: int
    provider: str
    account_id: str
    timezone_name: str
    server_url: str = ""
    installation_id: UUID | None = None
    namespace_id: str = ""
    health_folder_id: str = ""
    workouts_folder_id: str = ""
    source_start_at: str = ""
    health_folder: str = ""
    workouts_folder: str = ""
    legacy_default: bool = False
    connected: bool = True

    def __post_init__(self) -> None:
        if self.provider not in {"withings", "dropbox", "wger", "jefit"}:
            raise ValueError("Unsupported provider")
        if (
            isinstance(self.profile_id, bool)
            or self.profile_id <= 0
            or not self.account_id.strip()
        ):
            raise ValueError("A persisted profile and stable account ID are required")
        ZoneInfo(self.timezone_name)
        if self.provider == "jefit" and (
            self.legacy_default
            or not self.account_id.isascii()
            or not self.account_id.isdecimal()
            or self.account_id.startswith("0")
        ):
            raise ValueError("JEFIT requires an explicit canonical account")
        if self.provider == "wger":
            if not self.installation_id or not self.server_url:
                raise ValueError("Wger requires an installation UUID and server URL")
        elif self.installation_id or self.server_url:
            raise ValueError("Installation identity is only supported for Wger")
        if self.provider == "dropbox":
            if (
                not self.namespace_id
                or not self.health_folder_id
                or not self.workouts_folder_id
                or not self.source_start_at
                or not all(
                    p.startswith("/") and p != "/"
                    for p in (self.health_folder, self.workouts_folder)
                )
            ):
                raise ValueError("Dropbox requires a namespace and two source folders")
            if datetime.fromisoformat(self.source_start_at).tzinfo is None:
                raise ValueError("Dropbox source cutoff requires a UTC offset")
        elif (
            self.namespace_id
            or self.health_folder
            or self.workouts_folder
            or self.health_folder_id
            or self.workouts_folder_id
            or self.source_start_at
        ):
            raise ValueError("Folder identity is only supported for Dropbox")

    def identity(self) -> dict[str, object]:
        return {
            "id": str(self.id),
            "profile_id": self.profile_id,
            "provider": self.provider,
            "account_id": self.account_id,
            "timezone_name": self.timezone_name,
            "server_url": self.server_url,
            "installation_id": str(self.installation_id)
            if self.installation_id
            else None,
            "health_folder_id": self.health_folder_id,
            "workouts_folder_id": self.workouts_folder_id,
            "source_start_at": self.source_start_at,
            "namespace_id": self.namespace_id,
            "health_folder": self.health_folder,
            "workouts_folder": self.workouts_folder,
            "legacy_default": self.legacy_default,
        }
