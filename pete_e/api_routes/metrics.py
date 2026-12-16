import hashlib
import hmac
import re
import time
from collections import deque
from threading import Lock

import fastapi
from fastapi import Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from pete_e.application.exceptions import ApplicationError
from pete_e.config import settings
from pete_e.domain.auth import AuthenticatedPrincipal
from pete_e.api_routes.dependencies import (
    DEFAULT_COMMAND_RATE_LIMIT_MAX_REQUESTS,
    DEFAULT_COMMAND_RATE_LIMIT_WINDOW_SECONDS,
    mark_authenticated_request,
    get_metrics_service,
    get_profile_service,
    validate_api_key,
)

router = fastapi.APIRouter()


@router.get("/metrics_overview")
def metrics_overview(
    request: Request,
    date: str = Query(...),
    profile: str | None = None,
    x_api_key: str = Header(None),
):
    principal = validate_api_key(request, x_api_key)
    try:
        return get_metrics_service().overview_for_profile(
            date,
            principal=principal,
            profile_slug=profile,
        )
    except ApplicationError:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail="Internal server error") from exc


@router.get("/daily_summary")
def daily_summary(
    request: Request,
    date: str = Query(...),
    profile: str | None = None,
    x_api_key: str = Header(None),
):
    principal = validate_api_key(request, x_api_key)
    try:
        return get_metrics_service().daily_summary_for_profile(
            date,
            principal=principal,
            profile_slug=profile,
        )
    except ApplicationError:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail="Internal server error") from exc


@router.get("/recent_workouts")
def recent_workouts(
    request: Request,
    days: int = Query(14, ge=1, le=90),
    end_date: str | None = Query(None),
    profile: str | None = None,
    x_api_key: str = Header(None),
):
    principal = validate_api_key(request, x_api_key)
    try:
        return get_metrics_service().recent_workouts(
            days=days, iso_end_date=end_date, principal=principal, profile_slug=profile,
        )
    except ApplicationError:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail="Internal server error") from exc


# One configured bearer, two fixed operations. Never persist a counter on a report read.
_read_lock = Lock()
_read_windows = {}


def _limit_coach_reads(operation, digest):
    with _read_lock:
        now = time.monotonic()
        if operation not in _read_windows or _read_windows[operation][0] != digest:
            _read_windows[operation] = (digest, deque())
        history = _read_windows[operation][1]
        while history and history[0] <= now - DEFAULT_COMMAND_RATE_LIMIT_WINDOW_SECONDS:
            history.popleft()
        if len(history) >= DEFAULT_COMMAND_RATE_LIMIT_MAX_REQUESTS:
            raise HTTPException(429, "Too many reads")
        history.append(now)


def _coach_access(
    request: Request, key: str | None, *, operation: str, parameter: str, value: str,
) -> tuple[AuthenticatedPrincipal, int]:
    # A bearer request must never fall through to a session or machine key.
    headers = request.headers
    if "authorization" not in headers:
        raise HTTPException(401, "Missing coach credential")
    match = re.fullmatch(r"(?i:Bearer) (pe_coach_[0-9a-f]{64})", headers["authorization"])
    digest = settings.PETEEEBOT_COACH_KEY_SHA256
    profile_id = settings.PETEEEBOT_COACH_PROFILE_ID
    if not match or len(headers.getlist("authorization")) != 1 or key is not None:
        raise HTTPException(401, "Invalid coach credential")
    actual = hashlib.sha256(match[1].encode()).hexdigest()
    expected = digest.get_secret_value().lower() if digest else ""
    if not profile_id or not hmac.compare_digest(actual.encode(), expected.encode()):
        raise HTTPException(401, "Invalid coach credential")
    if request.url.path != f"/api/v1/{operation}" or request.query_params.multi_items() != [(parameter, value)]:
        raise HTTPException(403, "Coach operation not permitted")
    principal = AuthenticatedPrincipal.for_machine(
        "chatgpt-coach", auth_scheme="api_key", scopes=(f"{operation}:read",),
    )
    mark_authenticated_request(request, principal)
    _limit_coach_reads(operation, digest)
    return principal, profile_id


@router.get("/coach_report")
def coach_report(request: Request, report: str = Query(...), x_api_key: str | None = Header(None)):
    principal, profile_id = _coach_access(
        request, x_api_key, operation="coach_report", parameter="report", value=report,
    )
    if report not in {"morning", "weekly"}:
        raise HTTPException(400, "Expected morning or weekly")
    return get_metrics_service().bound_coach_report(report, principal=principal, profile_id=profile_id)


@router.get("/coach_state")
def coach_state(
    request: Request,
    date: str = Query(...),
    profile: str | None = None,
    x_api_key: str = Header(None),
):
    if "authorization" in request.headers:
        principal, profile_id = _coach_access(
            request, x_api_key, operation="coach_state", parameter="date", value=date,
        )
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", date):
            raise HTTPException(400, "Expected YYYY-MM-DD")
        return get_metrics_service().bound_coach_state(date, principal=principal, profile_id=profile_id)
    principal = validate_api_key(request, x_api_key)
    try:
        return get_metrics_service().coach_state(date, principal=principal, profile_slug=profile)
    except ApplicationError:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail="Internal server error") from exc


@router.get("/goal_state")
def goal_state(
    request: Request,
    profile: str | None = None,
    x_api_key: str = Header(None),
):
    principal = validate_api_key(request, x_api_key)
    try:
        return get_metrics_service().goal_state(principal=principal, profile_slug=profile)
    except ApplicationError:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/user_notes")
def user_notes(request: Request, days: int = Query(14, ge=1, le=90), x_api_key: str = Header(None)):
    principal = validate_api_key(request, x_api_key)
    try:
        return get_metrics_service().user_notes(days=days, principal=principal)
    except ApplicationError:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/plan_context")
def plan_context(
    request: Request,
    date: str = Query(...),
    profile: str | None = None,
    x_api_key: str = Header(None),
):
    principal = validate_api_key(request, x_api_key)
    try:
        resolved = get_profile_service().resolve_profile(
            profile,
            principal=principal,
        )
        return get_metrics_service().plan_context(date, profile_id=resolved.id)
    except ApplicationError:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail="Internal server error") from exc


@router.get("/sse")
def sse(request: Request, x_api_key: str = Header(None)):
    validate_api_key(request, x_api_key)

    def event_generator():
        while True:
            yield f"data: {time.strftime('%Y-%m-%d %H:%M:%S')}\n\n"
            time.sleep(5)

    return StreamingResponse(event_generator(), media_type="text/event-stream")
