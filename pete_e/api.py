from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware
from starlette.responses import Response
from starlette.types import Scope

from pete_e.api_routes import (
    auth_router,
    logs_webhooks_router,
    metrics_router,
    nutrition_router,
    plan_router,
    root_router,
    status_sync_router,
    web_router,
)
from pete_e.api_routes.dependencies import (
    enforce_command_rate_limit,
    get_status_service,
    shutdown_job_service,
    validate_api_key,
)
from pete_e.api_errors import install_api_error_handlers
from pete_e.api_logging import install_request_logging_middleware
from pete_e.api_security import install_security_middleware
from pete_e.api_routes.logs_webhooks import github_webhook, logs
from pete_e.api_routes.status_sync import sync as sync
from pete_e.config import settings as _settings
from pete_e.cli.status import DEFAULT_TIMEOUT_SECONDS, render_results
from pete_e.domain.auth import ROLE_OPERATOR
from pete_e.api_routes.web import CONSOLE_ASSETS, STATIC_DIR
from pete_e.api_routes.apple_push import router as apple_push_router

settings = _settings  # Backward-compatible module export for tests/consumers.
API_V1_PREFIX = "/api/v1"
LEGACY_ROUTE_DEPRECATION_NOTE = (
    "Unversioned API routes remain available for transition only. "
    "New UI and machine clients should use /api/v1."
)

ROUTERS = (
    auth_router,
    root_router,
    metrics_router,
    nutrition_router,
    plan_router,
    status_sync_router,
    logs_webhooks_router,
)
WEB_ROUTERS = (web_router,)

__all__ = [
    "API_V1_PREFIX",
    "LEGACY_ROUTE_DEPRECATION_NOTE",
    "ROUTERS",
    "app",
    "auth_router",
    "github_webhook",
    "include_api_routers",
    "include_web_routers",
    "logs",
    "settings",
    "status",
    "sync",
    "web_router",
]

@asynccontextmanager
async def _lifespan(_app: FastAPI):
    try:
        yield
    finally:
        shutdown_job_service()


app = FastAPI(title="Pete-Eebot API", lifespan=_lifespan)
install_security_middleware(app)
install_api_error_handlers(app)
install_request_logging_middleware(app)


class ConsoleAssets(StaticFiles):
    """Only the installed, content-versioned URLs can skip revalidation."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        query = scope["query_string"].decode("latin-1")
        if response.status_code in (200, 304) and f"/static/{path}?{query}" in CONSOLE_ASSETS.values():
            response.headers["Cache-Control"] = "private, max-age=31536000, immutable"
        return response


def mount_static_assets(api_app: FastAPI) -> None:
    # Restrict compression to packaged assets. Never compress session pages
    # or API responses containing secrets alongside user-controlled content.
    assets = ConsoleAssets(directory=str(STATIC_DIR))
    api_app.mount("/static", GZipMiddleware(assets, compresslevel=5), name="static")


def include_api_routers(api_app: FastAPI) -> None:
    """Mount both legacy and versioned API routes during the transition."""

    for router in ROUTERS:
        api_app.include_router(router)
    for router in ROUTERS:
        api_app.include_router(router, prefix=API_V1_PREFIX)


def include_web_routers(api_app: FastAPI) -> None:
    """Mount server-rendered browser routes once, outside API versioning."""

    for router in WEB_ROUTERS:
        api_app.include_router(router)


include_api_routers(app)
include_web_routers(app)
app.include_router(apple_push_router)
mount_static_assets(app)


def status(
    request: Request,
    x_api_key: str = Header(None),
    timeout: float = Query(DEFAULT_TIMEOUT_SECONDS, ge=0.1, le=10.0),
):
    validate_api_key(request, x_api_key, required_session_role=ROLE_OPERATOR)
    enforce_command_rate_limit(request, "deep_status")
    try:
        service = get_status_service()
        cached = getattr(service, "run_checks_cached", None)
        results = (
            cached(timeout, cache_seconds=settings.PETEEEBOT_DEEP_STATUS_CACHE_SECONDS)
            if callable(cached)
            else service.run_checks(timeout=timeout)
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    checks = [{"name": r.name, "ok": r.ok, "detail": r.detail} for r in results]
    return {"ok": all(result["ok"] for result in checks), "checks": checks, "summary": render_results(results)}
