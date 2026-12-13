from __future__ import annotations

from typing import Any

import fastapi
from fastapi import Header, HTTPException, Query, Request

from pete_e.api_routes.dependencies import (
    enforce_command_rate_limit,
    get_nutrition_service,
    get_profile_service,
    validate_api_key,
)
from pete_e.application.exceptions import ApplicationError, DataAccessError
from pete_e.domain.auth import AuthenticatedPrincipal, ROLE_OPERATOR
from pete_e.domain.profile import UserProfile

router = fastapi.APIRouter()


def _resolve_profile(
    profile: str | None,
    *,
    principal: AuthenticatedPrincipal,
) -> UserProfile:
    try:
        return get_profile_service().resolve_profile(profile, principal=principal)
    except ApplicationError:
        raise
    except Exception as exc:
        raise DataAccessError("Failed to resolve nutrition profile.") from exc


@router.post("/nutrition/log-macros")
def log_macros(
    request: Request,
    payload: dict[str, Any] | None = None,
    profile: str | None = None,
    x_api_key: str = Header(None),
):
    principal = validate_api_key(request, x_api_key, required_session_role=ROLE_OPERATOR)
    enforce_command_rate_limit(request, "nutrition_log")
    try:
        resolved = _resolve_profile(profile, principal=principal)
        return get_nutrition_service().log_macros_for_profile(
            resolved.id,
            payload or {},
            timezone_name=resolved.timezone,
        )
    except ApplicationError:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail="Internal server error") from exc


@router.patch("/nutrition/log-macros/{log_id}")
def update_nutrition_log(
    log_id: int,
    request: Request,
    payload: dict[str, Any] | None = None,
    profile: str | None = None,
    x_api_key: str = Header(None),
):
    principal = validate_api_key(request, x_api_key, required_session_role=ROLE_OPERATOR)
    enforce_command_rate_limit(request, "nutrition_update")
    try:
        resolved = _resolve_profile(profile, principal=principal)
        return get_nutrition_service().update_log_for_profile(
            resolved.id,
            log_id,
            payload or {},
            timezone_name=resolved.timezone,
        )
    except ApplicationError:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail="Internal server error") from exc


@router.get("/nutrition/daily-summary")
def nutrition_daily_summary(
    request: Request,
    date: str = Query(...),
    profile: str | None = None,
    x_api_key: str = Header(None),
):
    principal = validate_api_key(request, x_api_key)
    try:
        resolved = _resolve_profile(profile, principal=principal)
        return get_nutrition_service().daily_summary_for_profile(resolved.id, date)
    except ApplicationError:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail="Internal server error") from exc

