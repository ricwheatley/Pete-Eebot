from __future__ import annotations

import hashlib
import hmac
import re
from datetime import datetime
from typing import Any

import fastapi
from fastapi import Header, HTTPException, Query, Request

from pete_e.api_routes.dependencies import (
    enforce_command_rate_limit,
    get_nutrition_service,
    get_profile_service,
    mark_authenticated_request,
    validate_api_key,
)
from pete_e.application.exceptions import ApplicationError, BadRequestError, DataAccessError
from pete_e.config import settings
from pete_e.domain.auth import AuthenticatedPrincipal, ROLE_OPERATOR, ROLE_READ_ONLY
from pete_e.domain.profile import UserProfile
from pete_e.infrastructure import nutrition_reader

router = fastapi.APIRouter()

_NUMBERS = {"protein_g", "carbs_g", "fat_g", "alcohol_g", "fiber_g", "estimated_total_calories"}
_NULLABLE = {"alcohol_g", "fiber_g", "estimated_total_calories", "meal_label", "context", "notes"}
_EDITABLE = _NUMBERS | {"timestamp", "confidence", "source", "meal_label", "context", "notes"}


def _validate_adapter_payload(data: dict[str, Any], *, create: bool) -> None:
    """Keep unrecognised data out of raw_payload_json. Domain validation handles ranges."""
    allowed = _EDITABLE | {"client_event_id"} if create else _EDITABLE
    required = {"client_event_id", "timestamp", "protein_g", "carbs_g", "fat_g"} if create else set()
    if not data or data.keys() - allowed or required - data.keys():
        raise BadRequestError("Missing or unsupported nutrition fields.")
    for name, value in data.items():
        if name in _NULLABLE and value is None:
            continue
        if name in _NUMBERS:
            if type(value) not in (int, float):
                raise BadRequestError("Expected numeric nutrition values.")
        elif not isinstance(value, str) or not value.strip() or "\x00" in value:
            raise BadRequestError("Expected non-empty nutrition text.")
    if "timestamp" in data:
        try:
            stamp = datetime.fromisoformat(data["timestamp"])
            if stamp.tzinfo is None or not 1 < stamp.year < 9999:
                raise ValueError
        except ValueError as exc:
            raise BadRequestError("An ISO timestamp with time zone is required.") from exc


def _access(
    request: Request, key: str | None, profile: str | None, operation: str, *, write: bool = False,
) -> tuple[UserProfile, dict[str, Any] | None]:
    adapter = "authorization" in request.headers
    if adapter:
        # Never let a failed bearer request fall back to a cookie or general key.
        match = re.fullmatch(r"(?i:Bearer) (pe_nut_[0-9a-f]{64})", request.headers["authorization"])
        if not match or key or len(request.headers.getlist("authorization")) != 1:
            raise HTTPException(401, "Invalid nutrition credential")
        if not request.url.path.startswith("/api/v1/nutrition/") or profile is not None:
            raise HTTPException(403, "Nutrition operation not permitted")

        managed = nutrition_reader.managed_by_environment()
        revision = None
        if managed:
            digest = settings.PETEEEBOT_NUTRITION_KEY_SHA256
            expected = digest.get_secret_value().lower() if digest else ""
            profile_id = settings.PETEEEBOT_NUTRITION_PROFILE_ID
            allow_write = settings.PETEEEBOT_NUTRITION_WRITES
        else:
            # Never cache a browser pairing or its permission level.
            try:
                pairing = nutrition_reader.resolve_reader()
            except Exception as exc:
                raise DataAccessError("Nutrition pairing unavailable.") from exc
            profile_id, expected, revision, allow_write = pairing or (None, "", None, False)

        actual = hashlib.sha256(match[1].encode()).hexdigest()
        if not profile_id or not hmac.compare_digest(actual.encode(), expected.encode()):
            raise HTTPException(401, "Invalid nutrition credential")
        if write and not allow_write:
            raise HTTPException(403, "Nutrition operation not permitted")
        if write and not managed and request.headers.getlist("x-nutrition-revision") != [revision]:
            raise HTTPException(409, "Nutrition access changed. Check permissions again.")
        access = {
            "management": "server" if managed else "console",
            "writes_enabled": allow_write,
            "revision": revision if allow_write else None,
        }
        scopes = ("nutrition:read", "nutrition:write") if write else ("nutrition:read",)
        principal = AuthenticatedPrincipal.for_machine(
            "chatgpt-nutrition", auth_scheme="api_key", scopes=scopes,
        )
        mark_authenticated_request(request, principal)
    else:
        principal = validate_api_key(
            request, key, required_session_role=ROLE_OPERATOR if write else ROLE_READ_ONLY,
        )
    if write or adapter:
        enforce_command_rate_limit(request, operation)
    try:
        service = get_profile_service()
        if adapter:
            return service.resolve_nutrition_profile(profile_id, principal=principal), access
        return service.resolve_profile(profile, principal=principal), None
    except ApplicationError:
        raise
    except Exception as exc:
        raise DataAccessError("Failed to resolve nutrition profile.") from exc


@router.get("/nutrition/access")
def nutrition_access(request: Request, profile: str | None = None, x_api_key: str = Header(None)):
    """Check the scoped credential without returning profile or nutrition data."""
    if "authorization" not in request.headers:
        raise HTTPException(401, "Nutrition credential required")
    _, access = _access(request, x_api_key, profile, "nutrition_access")
    return access


@router.post("/nutrition/log-macros")
def log_macros(
    request: Request,
    payload: dict[str, Any] | None = None,
    profile: str | None = None,
    x_api_key: str = Header(None),
):
    resolved, adapter = _access(request, x_api_key, profile, "nutrition_log", write=True)
    if adapter:
        _validate_adapter_payload(payload or {}, create=True)
    return get_nutrition_service().log_macros_for_profile(
        resolved.id, payload or {}, timezone_name=resolved.timezone,
        **({"strict_replay": True} if adapter else {}),
    )


@router.get("/nutrition/log-macros")
def get_nutrition_log(
    request: Request,
    log_id: int | None = None,
    client_event_id: str | None = None,
    profile: str | None = None,
    x_api_key: str = Header(None),
):
    resolved, _ = _access(request, x_api_key, profile, "nutrition_read")
    return get_nutrition_service().get_log_for_profile(
        resolved.id, log_id=log_id, client_event_id=client_event_id,
    )


@router.patch("/nutrition/log-macros/{log_id}")
def update_nutrition_log(
    log_id: int,
    request: Request,
    payload: dict[str, Any] | None = None,
    profile: str | None = None,
    x_api_key: str = Header(None),
):
    resolved, adapter = _access(request, x_api_key, profile, "nutrition_update", write=True)
    options = {}
    if adapter:
        _validate_adapter_payload(payload or {}, create=False)
        revision = re.fullmatch(r'"([0-9a-f]{64})"', request.headers.get("if-match", ""))
        if not revision or len(request.headers.getlist("if-match")) != 1:
            raise BadRequestError("Supply the current nutrition revision in If-Match.")
        options["expected_revision"] = revision[1]
    return get_nutrition_service().update_log_for_profile(
        resolved.id, log_id, payload or {}, timezone_name=resolved.timezone, **options,
    )


@router.get("/nutrition/daily-summary")
def nutrition_daily_summary(
    request: Request,
    date: str = Query(...),
    profile: str | None = None,
    x_api_key: str = Header(None),
):
    resolved, _ = _access(request, x_api_key, profile, "nutrition_summary")
    return get_nutrition_service().daily_summary_for_profile(resolved.id, date)
