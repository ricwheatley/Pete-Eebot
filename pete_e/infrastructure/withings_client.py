# Withings API client. Runtime OAuth tokens use WITHINGS_TOKEN_FILE when configured.

"""Withings API client for Pete-E."""

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

import requests
from datetime import datetime, timedelta, timezone

from pydantic import SecretStr
from zoneinfo import ZoneInfo
from pete_e.infrastructure.connection_credentials import connection_operation
from pete_e.domain.provider_connection import ConnectionUnavailable

from pete_e.config import get_env, settings
from pete_e.infrastructure.log_utils import log_message
from pete_e.domain.token_storage import TokenStorage
from pete_e.infrastructure.token_storage import JsonFileTokenStorage


def _unwrap_secret(value):
    if isinstance(value, SecretStr):
        return value.get_secret_value()
    return value


RATE_LIMIT_STATUS = 429
MAX_RATE_LIMIT_RETRIES = 3


@dataclass
class WithingsTokenState:
    requires_reauth: bool
    reason: Optional[str] = None
    last_refresh_utc: Optional[datetime] = None
    last_error_status: Optional[int] = None
    last_http_status: Optional[int] = None


class WithingsReauthRequired(RuntimeError):
    """Raised when the Withings refresh token is no longer valid."""

    def __init__(self, message: str, *, status: Optional[int] = None, http_status: Optional[int] = None):
        super().__init__(message)
        self.status = status
        self.http_status = http_status


def configured_withings_token_file() -> Path:
    """Return the runtime Withings token path, preferring explicit configuration."""

    raw_path = get_env("WITHINGS_TOKEN_FILE", None)
    if raw_path:
        return Path(str(raw_path)).expanduser()
    return WithingsClient.DEFAULT_TOKEN_FILE


class WithingsClient:
    """A client to interact with the Withings API."""

    CONFIG_DIR = Path.home() / ".config" / "pete_eebot"
    DEFAULT_TOKEN_FILE = CONFIG_DIR / ".withings_tokens.json"
    TOKEN_FILE = DEFAULT_TOKEN_FILE

    def __init__(self, request_timeout: float = 30.0, *, token_storage: Optional[TokenStorage] = None, connection_access=None, credentials=None):
        """Initializes the client with credentials from settings or token file."""
        self._connection_access = connection_access
        self.binding = connection_access.binding if connection_access else None
        self._timezone = ZoneInfo(self.binding.timezone_name) if self.binding else timezone.utc
        self.client_id = credentials.get("client_id") if credentials is not None else settings.WITHINGS_CLIENT_ID
        self.client_secret = credentials.get("client_secret") if credentials is not None else _unwrap_secret(settings.WITHINGS_CLIENT_SECRET)
        self.redirect_uri = settings.WITHINGS_REDIRECT_URI
        self._request_timeout = request_timeout

        self._token_storage: TokenStorage = token_storage or JsonFileTokenStorage(configured_withings_token_file())
        self._cached_tokens: Dict[str, Any] = {}

        # Try to load existing tokens from configured storage
        self.access_token = None
        self.refresh_token = None

        tokens = self._load_tokens_from_storage()
        if tokens:
            log_message("Loaded Withings tokens from storage.", "INFO")

        # Fallback to .env if no token file
        if not self.refresh_token and self._connection_access is None and credentials is None:
            self.refresh_token = _unwrap_secret(settings.WITHINGS_REFRESH_TOKEN)
            log_message("Using refresh token from .env", "INFO")

        self.token_url = "https://wbsapi.withings.net/v2/oauth2"
        self.measure_url = "https://wbsapi.withings.net/measure"
        self.user_url = "https://wbsapi.withings.net/v2/user"
        self._token_state = WithingsTokenState(requires_reauth=False)

    def _save_tokens(self, tokens: dict) -> None:
        """Persist tokens (with expiry) using the configured storage."""

        tokens_to_save = dict(tokens)

        expires_in = tokens_to_save.get("expires_in")
        if expires_in:
            tokens_to_save["expires_at"] = int(datetime.now(timezone.utc).timestamp()) + int(expires_in)

        try:
            self._token_storage.save_tokens(tokens_to_save)
        except Exception as exc:  # pragma: no cover - defensive logging
            if self._connection_access is not None:
                raise ConnectionUnavailable("Withings credential storage failed") from None
            log_message(f"Failed to save Withings tokens: {exc}", "WARN")
            return

        self._cached_tokens = tokens_to_save
        log_message("Saved Withings tokens via token storage.", "INFO")

    @connection_operation
    def ensure_fresh_token(self) -> None:
        """Ensure access token is present and not expired, refresh if needed."""
        if self._connection_access is not None:
            self._load_tokens_from_storage()
        if not self.access_token or not self.refresh_token:
            log_message("No access/refresh token loaded, attempting refresh.", "WARN")
            self._refresh_access_token()
            return

        latest_tokens = self._load_tokens_from_storage()
        if latest_tokens:
            tokens = latest_tokens
        else:
            tokens = self._cached_tokens
        expires_at = tokens.get("expires_at") if tokens else None

        if expires_at is None:
            log_message("No expires_at in Withings token data, refreshing immediately.", "WARN")
            self._refresh_access_token()
            return

        if expires_at:
            now_ts = int(datetime.now(timezone.utc).timestamp())
            if now_ts >= expires_at - 60:  # refresh a minute early
                log_message("Access token expired or near expiry, refreshing.", "INFO")
                self._refresh_access_token()

    def get_token_state(self) -> WithingsTokenState:
        """Returns the current understanding of the refresh token state."""
        return self._token_state
    
    @connection_operation
    def ping(self) -> str:
        """Performs a lightweight Withings API call to confirm connectivity (user.metrics scope)."""
        # Make sure tokens are loaded and fresh
        self.ensure_fresh_token()

        def _reason(data: dict) -> str:
            body = data.get("body") if isinstance(data.get("body"), dict) else {}
            return str(
                data.get("error")
                or data.get("message")
                or body.get("message")
                or body.get("error")
                or data.get("status")
            )

        try:
            response = requests.post(
                self.measure_url,
                headers={"Authorization": f"Bearer {self.access_token}"},
                data={"action": "getmeas", "meastype": 1, "category": 1, "limit": 1},
                timeout=self._request_timeout,
            )
            response.raise_for_status()
        except requests.HTTPError as exc:
            payload = None
            try:
                payload = exc.response.json()
            except Exception:
                payload = None
            reason = _reason(payload or {})
            if payload and self._needs_reauth(reason, payload):
                self._token_state = WithingsTokenState(
                    requires_reauth=True,
                    reason=reason,
                    last_refresh_utc=self._token_state.last_refresh_utc,
                    last_error_status=payload.get("status") if isinstance(payload.get("status"), int) else None,
                    last_http_status=exc.response.status_code if exc.response else None,
                )
                raise WithingsReauthRequired(
                    reason,
                    status=payload.get("status") if isinstance(payload.get("status"), int) else None,
                    http_status=exc.response.status_code if exc.response else None,
                )
            raise RuntimeError(f"Withings ping failed: {reason or exc}") from exc
        except requests.exceptions.RequestException as exc:
            log_message(f"Withings ping request failed: {exc}", "ERROR")
            raise RuntimeError(f"Withings ping request failed: {exc}") from exc

        payload = self._parse_json(response, context="ping")
        status = payload.get("status")
        if status == 0:
            self._token_state = WithingsTokenState(
                requires_reauth=False,
                reason=None,
                last_refresh_utc=self._token_state.last_refresh_utc,
                last_error_status=None,
                last_http_status=response.status_code,
            )
            return "metrics reachable"

        reason = _reason(payload)
        if self._needs_reauth(reason, payload):
            self._token_state = WithingsTokenState(
                requires_reauth=True,
                reason=reason,
                last_refresh_utc=self._token_state.last_refresh_utc,
                last_error_status=status if isinstance(status, int) else None,
                last_http_status=response.status_code,
            )
            raise WithingsReauthRequired(
                reason,
                status=status if isinstance(status, int) else None,
                http_status=response.status_code,
            )

        raise RuntimeError(f"Withings ping failed: {reason}")


    @connection_operation
    def _refresh_access_token(self) -> dict:
        """Exchanges the refresh token for a new access token and persists it."""
        if self._connection_access is not None:
            self._load_tokens_from_storage()
        log_message("Refreshing Withings access token.", "INFO")
        data = {
            "action": "requesttoken",
            "grant_type": "refresh_token",
            "client_id": self.client_id,
            "client_secret": _unwrap_secret(self.client_secret),
            "refresh_token": _unwrap_secret(self.refresh_token),
        }

        response = requests.post(self.token_url, data=data, timeout=self._request_timeout)
        try:
            payload = self._parse_json(response, context="token refresh")
        except RuntimeError as exc:
            raise WithingsReauthRequired("Failed to parse refresh response") from exc

        if payload.get("status") != 0:
            self._handle_refresh_failure(response, payload)
            raise WithingsReauthRequired(f"Refresh failed: {payload}")

        body = payload.get("body", {})
        if self.binding and str(body.get("userid", "")) != self.binding.account_id:
            raise ConnectionUnavailable("Withings refresh account identity mismatch")
        self.access_token = body.get("access_token")
        self.refresh_token = body.get("refresh_token")

        if not self.access_token or not self.refresh_token:
            raise WithingsReauthRequired("Refresh returned incomplete credentials")

        # Persist both tokens and expiry
        body_to_save = {
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "expires_in": body.get("expires_in", 3600),
        }
        if self.binding:
            body_to_save["userid"] = body["userid"]
        self._save_tokens(body_to_save)

        self._token_state = WithingsTokenState(
            requires_reauth=False,
            reason=None,
            last_refresh_utc=datetime.now(timezone.utc),
            last_error_status=None,
            last_http_status=response.status_code,
        )
        log_message("Successfully refreshed Withings access token.", "INFO")
        return body

    def _load_tokens_from_storage(self) -> Dict[str, Any]:
        try:
            tokens = self._token_storage.read_tokens()
        except Exception as exc:  # pragma: no cover - defensive logging
            if self._connection_access is not None:
                raise ConnectionUnavailable("Withings credential storage failed") from None
            log_message(f"Failed to load tokens from storage: {exc}", "WARN")
            return {}

        if self.binding:
            if not tokens or str(tokens.get("userid", "")) != self.binding.account_id or not tokens.get("refresh_token"):
                raise ConnectionUnavailable("Withings credential account identity is missing or mismatched")
            self.client_id = tokens["client_id"]
            self.client_secret = tokens["client_secret"]
        if not tokens:
            return {}

        self._cached_tokens = dict(tokens)
        self.refresh_token = tokens.get("refresh_token") if self.binding else tokens.get("refresh_token") or self.refresh_token
        self.access_token = tokens.get("access_token") if self.binding else tokens.get("access_token") or self.access_token
        return self._cached_tokens

    def _parse_json(self, response: requests.Response, *, context: str) -> dict:
        """Safely parses a JSON response, raising a runtime error if parsing fails."""
        try:
            return response.json()
        except ValueError as exc:
            log_message(f"Failed to parse Withings {context} response as JSON: {exc}", "ERROR")
            raise RuntimeError(f"Invalid JSON response from Withings during {context}.") from exc

    def _handle_refresh_failure(self, response: requests.Response, payload: Optional[dict] = None) -> None:
        """Updates token state and raises if the failure requires a manual reauthorisation."""
        if payload is None:
            try:
                payload = response.json()
            except ValueError:
                payload = None

        reason_parts = []
        status_code: Optional[int] = None

        if payload:
            status_code = payload.get("status") if isinstance(payload.get("status"), int) else status_code
            for key in ("error_description", "error", "message"):
                value = payload.get(key)
                if value:
                    reason_parts.append(str(value))
            body = payload.get("body")
            if isinstance(body, dict):
                body_message = body.get("message") or body.get("error")
                if body_message:
                    reason_parts.append(str(body_message))

        reason = " ".join(reason_parts).strip() or f"HTTP {response.status_code}"

        if self._needs_reauth(reason, payload):
            self._token_state = WithingsTokenState(
                requires_reauth=True,
                reason=reason,
                last_refresh_utc=self._token_state.last_refresh_utc,
                last_error_status=status_code,
                last_http_status=response.status_code,
            )
            raise WithingsReauthRequired(
                reason,
                status=status_code,
                http_status=response.status_code,
            )

        self._token_state = WithingsTokenState(
            requires_reauth=False,
            reason=None,
            last_refresh_utc=self._token_state.last_refresh_utc,
            last_error_status=status_code,
            last_http_status=response.status_code,
        )

    def _needs_reauth(self, reason: str, payload: Optional[dict]) -> bool:
        """Heuristically determines whether the refresh token is irrecoverable."""
        reason_lower = (reason or "").lower()
        if payload:
            status_val = payload.get("status")
            if isinstance(status_val, int) and status_val in {101, 106, 256, 264, 284, 285, 286, 300, 343, 601}:
                return True

            error_val = str(payload.get("error") or "").lower()
            if error_val in {"invalid_grant", "invalid_request", "invalid_token"}:
                return True

            body = payload.get("body")
            if isinstance(body, dict):
                body_msg = str(body.get("message") or body.get("error") or "").lower()
                if "invalid" in body_msg and "token" in body_msg:
                    return True
                if "refresh token" in body_msg and ("expired" in body_msg or "revoked" in body_msg):
                    return True

        if "invalid" in reason_lower and "token" in reason_lower:
            return True
        if "refresh token" in reason_lower and ("expired" in reason_lower or "revoked" in reason_lower):
            return True
        return False

    def _fetch_measures(self, start: datetime, end: datetime) -> dict:
        """Fetches Withings measures for a given time window."""
        # Ensure tokens are loaded and valid before API call
        self.ensure_fresh_token()

        params = {
            "action": "getmeas",
            "category": 1,
            "startdate": int(start.timestamp()),
            "enddate": int(end.timestamp()),
        }
        backoff = 30
        last_response = None

        for attempt in range(1, MAX_RATE_LIMIT_RETRIES + 1):
            try:
                response = requests.get(
                    self.measure_url,
                    headers={"Authorization": f"Bearer {self.access_token}"},
                    params=params,
                    timeout=self._request_timeout,
                )
            except requests.exceptions.RequestException as exc:
                log_message(f"Withings measures request failed: {exc}", "ERROR")
                raise

            if response.status_code == RATE_LIMIT_STATUS:
                if attempt == MAX_RATE_LIMIT_RETRIES:
                    log_message("Withings API rate limit hit repeatedly; giving up.", "ERROR")
                    response.raise_for_status()

                retry_after = response.headers.get("Retry-After")
                wait_seconds = None

                if retry_after:
                    try:
                        wait_seconds = int(float(retry_after))
                    except ValueError:
                        wait_seconds = None

                if wait_seconds is None:
                    wait_seconds = backoff

                log_message(
                    (
                        f"Withings API returned 429 (attempt {attempt}/{MAX_RATE_LIMIT_RETRIES}). "
                        f"Retrying in {wait_seconds}s."
                    ),
                    "WARN",
                )

                time.sleep(wait_seconds)
                backoff = min(wait_seconds * 2, 300)
                last_response = response
                continue

            response.raise_for_status()
            return response.json()

        if last_response is not None:
            last_response.raise_for_status()
        raise RuntimeError("Unexpected failure fetching Withings measures.")

    @staticmethod
    def _decode_measure_value(measure: Dict[str, Any]) -> float | None:
        raw_value = measure.get("value")
        raw_unit = measure.get("unit", 0)
        if raw_value is None:
            return None
        try:
            return float(raw_value) * (10 ** int(raw_unit))
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _sort_measure_groups(measure_groups: list[dict]) -> list[dict]:
        return sorted(
            measure_groups,
            key=lambda group: (
                int(group.get("date") or 0),
                int(group.get("created") or 0),
                int(group.get("modified") or 0),
                int(group.get("grpid") or 0),
            ),
        )

    def _collect_measure_type_values(self, measure_groups: list[dict]) -> Dict[int, float]:
        values: Dict[int, float] = {}
        for group in self._sort_measure_groups(measure_groups):
            measures = group.get("measures", [])
            if not isinstance(measures, list):
                continue
            for measure in measures:
                if not isinstance(measure, dict):
                    continue
                measure_type = measure.get("type")
                if not isinstance(measure_type, int):
                    continue
                scaled_value = self._decode_measure_value(measure)
                if scaled_value is None:
                    continue
                values[measure_type] = scaled_value
        return values

    @connection_operation
    def get_summary(self, days_back: int = 1) -> dict:
        """
        Returns a summary dict for a given day.
        Includes decoded Withings measure values and derived body composition percentages.
        """
        # Ensure tokens are valid before fetching measures
        self.ensure_fresh_token()

        tz = self._timezone
        today = datetime.now(tz).date()
        from pete_e.domain.command_target import current_target
        target = current_target()
        if target is not None:
            today = target.local_date
        target_date = today - timedelta(days=days_back)
        start = datetime(target_date.year, target_date.month, target_date.day, tzinfo=tz)
        end = start + timedelta(days=1)

        js = self._fetch_measures(start, end)
        if js.get("status") != 0:
            raise RuntimeError(f"Withings fetch failed: {js}")

        measure_groups = js.get("body", {}).get("measuregrps", [])
        if not measure_groups:
            log_message(
                f"No Withings measures found for {target_date.isoformat()}.", "WARN"
            )
            return {"date": target_date.isoformat(), "measure_groups": []}

        ordered_groups = self._sort_measure_groups(list(measure_groups))
        measure_type_values = self._collect_measure_type_values(ordered_groups)

        row = {
            "date": target_date.isoformat(),
            "measure_groups": ordered_groups,
            "measure_type_values": {
                str(type_id): value
                for type_id, value in sorted(measure_type_values.items())
            },
        }

        weight_value = measure_type_values.get(1)
        fat_free_mass_value = measure_type_values.get(5)
        fat_value = measure_type_values.get(6)
        fat_mass_value = measure_type_values.get(8)
        muscle_value = measure_type_values.get(76)
        water_mass_value = measure_type_values.get(77)
        bone_mass_value = measure_type_values.get(88)
        visceral_fat_value = measure_type_values.get(170)
        bmr_value = measure_type_values.get(226)
        metabolic_age_value = measure_type_values.get(227)
        nerve_health_value = measure_type_values.get(167)

        row["weight"] = round(weight_value, 2) if weight_value is not None else None
        row["fat_percent"] = round(fat_value, 2) if fat_value is not None else None
        row["fat_free_mass_kg"] = round(fat_free_mass_value, 2) if fat_free_mass_value is not None else None
        row["fat_mass_kg"] = round(fat_mass_value, 2) if fat_mass_value is not None else None
        row["muscle_mass_kg"] = round(muscle_value, 2) if muscle_value is not None else None
        row["muscle_mass"] = row["muscle_mass_kg"]
        row["water_mass_kg"] = round(water_mass_value, 2) if water_mass_value is not None else None
        row["bone_mass_kg"] = round(bone_mass_value, 2) if bone_mass_value is not None else None
        row["visceral_fat_index"] = round(visceral_fat_value, 2) if visceral_fat_value is not None else None
        row["bmr_kcal_day"] = round(bmr_value, 2) if bmr_value is not None else None
        row["metabolic_age_years"] = round(metabolic_age_value, 2) if metabolic_age_value is not None else None
        row["nerve_health_score_feet"] = round(nerve_health_value, 3) if nerve_health_value is not None else None
        if muscle_value is not None and weight_value not in (None, 0):
            row["muscle_percent"] = round((muscle_value / weight_value) * 100, 2)
        else:
            row["muscle_percent"] = None
        if water_mass_value is not None and weight_value not in (None, 0):
            row["water_percent"] = round((water_mass_value / weight_value) * 100, 2)
        else:
            row["water_percent"] = None

        log_message(
            f"Successfully fetched Withings summary for {target_date.isoformat()}.",
            "INFO",
        )
        return row















