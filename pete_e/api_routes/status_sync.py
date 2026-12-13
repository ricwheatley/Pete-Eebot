import fastapi
from fastapi import Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from pete_e.api_routes.dependencies import (
    DEFAULT_SYNC_TIMEOUT_SECONDS,
    audit_command_event,
    enforce_command_rate_limit,
    get_job_service,
    require_global_read,
    prepare_profile_command,
    get_status_service,
    prepare_job_context,
    validate_api_key,
)
from pete_e.api_errors import get_or_create_correlation_id
from pete_e.application.exceptions import ApplicationError
from pete_e.application.sync import run_sync_with_retries
from pete_e.application import alerts
from pete_e.cli.status import DEFAULT_TIMEOUT_SECONDS, render_results, run_readiness_checks
from pete_e.config import settings
from pete_e import observability
from pete_e.domain.auth import ROLE_OPERATOR

router = fastapi.APIRouter()


def _checks_payload(results):
    checks = [{"name": r.name, "ok": r.ok, "detail": r.detail} for r in results]
    for check in checks:
        if not check["ok"]:
            alerts.emit_auth_expiry_if_needed(provider=check["name"], detail=check["detail"])
    return {
        "ok": all(result["ok"] for result in checks),
        "checks": checks,
        "summary": render_results(results),
    }


def _json_response(payload: dict, *, status_code: int = 200):
    return JSONResponse(content=payload, status_code=status_code)


@router.get("/healthz")
def healthz():
    return {"ok": True, "status": "live"}


@router.get("/readyz")
def readyz(timeout: float = Query(DEFAULT_TIMEOUT_SECONDS, ge=0.1, le=5.0)):
    try:
        detailed_payload = _checks_payload(run_readiness_checks(timeout=timeout))
        ok = bool(detailed_payload["ok"])
    except Exception:
        ok = False
    payload = {"ok": ok, "status": "healthy" if ok else "unhealthy"}
    return _json_response(payload, status_code=200 if ok else 503)


@router.get("/metrics")
def prometheus_metrics(request: Request, x_api_key: str = Header(None)):
    require_global_read(validate_api_key(request, x_api_key))
    body = observability.render_prometheus()
    return PlainTextResponse(body, media_type="text/plain; version=0.0.4; charset=utf-8")


@router.get("/status")
def status(
    request: Request,
    x_api_key: str = Header(None),
    timeout: float = Query(DEFAULT_TIMEOUT_SECONDS, ge=0.1, le=10.0),
):
    require_global_read(validate_api_key(request, x_api_key, required_session_role=ROLE_OPERATOR))
    enforce_command_rate_limit(request, "deep_status")
    try:
        status_service = get_status_service()
        cached = getattr(status_service, "run_checks_cached", None)
        if callable(cached):
            results = cached(
                timeout,
                cache_seconds=settings.PETEEEBOT_DEEP_STATUS_CACHE_SECONDS,
            )
        else:  # Compatibility for narrow service test doubles.
            results = status_service.run_checks(timeout=timeout)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    return _checks_payload(results)


@router.post("/sync")
def sync(
    request: Request,
    profile: str | None = Query(None, description="Explicit coached profile slug"),
    idempotency_key: str | None = Header(None, alias="Idempotency-Key", description="UUID identifying exact request inputs"),
    x_api_key: str = Header(None),
    days: int = Query(7, ge=1),
    retries: int = Query(3, ge=0),
    timeout: float = Query(DEFAULT_SYNC_TIMEOUT_SECONDS, ge=1, le=900),
):
    validate_api_key(request, x_api_key, required_session_role=ROLE_OPERATOR)
    enforce_command_rate_limit(request, "sync")
    job_id = prepare_job_context(request, "sync")
    summary = {"days": days, "retries": retries}
    audit_command_event(request, command="sync", outcome="started", summary=summary)
    try:
        correlation_id = get_or_create_correlation_id(request)
        requester = getattr(getattr(request, "state", None), "auth_user", None)
        target = prepare_profile_command(request, "sync", summary)
        result = get_job_service().run_callback(
            command_target=target,
            job_id=job_id,
            operation="sync",
            callback=lambda: run_sync_with_retries(days=days, retries=retries),
            requester=requester,
            request_id=correlation_id,
            correlation_id=correlation_id,
            request_summary=summary,
            timeout_seconds=timeout,
            auth_scheme=getattr(getattr(request, "state", None), "auth_scheme", None),
            result_summary_builder=lambda sync_result: sync_result.summary_line(days=days),
        )
    except Exception as exc:
        audit_command_event(
            request,
            command="sync",
            outcome="failed",
            summary={"status_code": getattr(exc, "status_code", 500), "error": str(getattr(exc, "detail", exc))},
            level="ERROR",
        )
        if isinstance(exc, (HTTPException, ApplicationError)):
            raise
        raise HTTPException(status_code=500, detail=str(exc))

    response = {
        "success": result.success,
        "attempts": result.attempts,
        "failed_sources": result.failed_sources,
        "source_statuses": result.source_statuses,
        "undelivered_alerts": result.undelivered_alerts,
        "label": result.label,
        "summary": result.summary_line(days=days),
        "job_id": job_id,
    }
    audit_command_event(request, command="sync", outcome="succeeded", summary=response)
    return response
