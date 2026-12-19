import concurrent.futures
import contextvars
from contextlib import contextmanager
import hashlib
import hmac
import re
import secrets
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from pathlib import Path
import subprocess
import sys
import threading
import time
import uuid
from typing import Any, Callable, Mapping, TypeVar

from fastapi import Header, HTTPException, Request

from pete_e.api_errors import get_or_create_correlation_id
from pete_e.api_logging import session_fingerprint
from pete_e.client_identity import client_identity
from pete_e.application.trend_history import DEFAULT_CHART_DAYS
from pete_e.application.api_services import MetricsService, PlanService, StatusService
from pete_e.application.composition import provide_metrics_service
from pete_e import trend_timing
from pete_e.application import alerts
from pete_e.application.concurrency_guard import OperationInProgress, high_risk_operation_guard
from pete_e.application.jobs import ApplicationJobService
from pete_e.application.github_deploy_webhook import GitHubDeliveryLedger
from pete_e.application.message_preview import MessagePreviewService
from pete_e.application.morning_report import MorningReportOperation
from pete_e.application.nutrition_service import NutritionService
from pete_e.application.profile_service import (
    ProfileService,
    require_global_read as require_global_read,
    require_global_command as require_global_command,
)
from pete_e.application.user_service import UserService, normalize_login
from pete_e.config import get_env, settings
from pete_e.domain.auth import (
    AuthenticatedPrincipal,
    AuthUser,
    ROLE_OPERATOR,
    ROLE_OWNER,
    ROLE_READ_ONLY,
    RoleName,
    normalize_role,
    PROFILE_READ_ALL_SCOPE,
    GLOBAL_COMMAND_SCOPE,
)
from pete_e.infrastructure import log_utils
from pete_e.logging_setup import bind_log_context, reset_log_context
from pete_e.infrastructure.postgres_dal import PostgresDal
from pete_e.infrastructure.profile_repository import PostgresProfileRepository
from pete_e.infrastructure.job_repository import PostgresApplicationJobRepository
from pete_e.infrastructure.edge_security_repository import (
    PostgresEdgeSecurityRepository,
    RateLimitDecision,
    RateLimitRule,
)
from pete_e.infrastructure.user_repository import PostgresUserRepository
from pete_e import observability

T = TypeVar("T")

DEFAULT_COMMAND_RATE_LIMIT_MAX_REQUESTS = int(get_env("PETEEEBOT_COMMAND_RATE_LIMIT_MAX_REQUESTS", 10))
DEFAULT_COMMAND_RATE_LIMIT_WINDOW_SECONDS = float(get_env("PETEEEBOT_COMMAND_RATE_LIMIT_WINDOW_SECONDS", 60.0))
DEFAULT_LOGIN_RATE_LIMIT_MAX_ATTEMPTS = int(get_env("PETEEEBOT_LOGIN_RATE_LIMIT_MAX_ATTEMPTS", 5))
DEFAULT_LOGIN_RATE_LIMIT_WINDOW_SECONDS = float(get_env("PETEEEBOT_LOGIN_RATE_LIMIT_WINDOW_SECONDS", 300.0))
DEFAULT_LOGIN_LOCKOUT_SECONDS = float(get_env("PETEEEBOT_LOGIN_LOCKOUT_SECONDS", 900.0))
DEFAULT_LOGIN_BACKOFF_BASE_SECONDS = float(get_env("PETEEEBOT_LOGIN_BACKOFF_BASE_SECONDS", 1.0))
DEFAULT_SYNC_TIMEOUT_SECONDS = float(get_env("PETEEEBOT_SYNC_TIMEOUT_SECONDS", 300.0))
DEFAULT_PROCESS_TIMEOUT_SECONDS = float(get_env("PETEEEBOT_PROCESS_TIMEOUT_SECONDS", 900.0))
CSRF_HEADER_NAME = "X-CSRF-Token"
SAFE_HTTP_METHODS = {"GET", "HEAD", "OPTIONS", "TRACE"}
MACHINE_API_KEY_EXACT_PATHS = frozenset(
    {
        "/metrics_overview",
        "/daily_summary",
        "/recent_workouts",
        "/coach_state",
        "/goal_state",
        "/user_notes",
        "/plan_context",
        "/sse",
        "/metrics",
        "/nutrition/daily-summary",
        "/nutrition/log-macros",
        "/plan_for_day",
        "/plan_for_week",
        "/plan_decision_trace",
        "/run_pete_plan_async",
        "/status",
        "/sync",
        "/logs",
    }
)
MACHINE_API_KEY_PREFIX_PATHS = frozenset({"/nutrition/log-macros/"})

_dal: PostgresDal | None = None
_metrics_service: MetricsService | None = None
_nutrition_service: NutritionService | None = None
_plan_service: PlanService | None = None
_status_service: StatusService | None = None
_user_service: UserService | None = None
_profile_service: ProfileService | None = None
_job_service: ApplicationJobService | None = None
_edge_security_repository: PostgresEdgeSecurityRepository | None = None
_job_service_lock = threading.Lock()
_edge_security_repository_lock = threading.Lock()
_command_executor = concurrent.futures.ThreadPoolExecutor(
    max_workers=4,
    thread_name_prefix="api-command",
)
def _http_exception(status_code: int, detail, headers: dict[str, str] | None = None) -> HTTPException:
    try:
        return HTTPException(status_code=status_code, detail=detail, headers=headers)
    except TypeError:
        return HTTPException(status_code=status_code, detail=detail)


def _secret_to_str(value) -> str:
    getter = getattr(value, "get_secret_value", None)
    if callable(getter):
        return getter()
    return "" if value is None else str(value)


def configured_api_key() -> str:
    configured = _secret_to_str(settings.PETEEEBOT_API_KEY).strip()
    if not configured:
        raise HTTPException(status_code=503, detail="PETEEEBOT_API_KEY is not configured")
    return configured


def session_cookie_name() -> str:
    return str(get_env("PETEEEBOT_SESSION_COOKIE_NAME", "peteeebot_session") or "peteeebot_session")


def csrf_cookie_name() -> str:
    return str(get_env("PETEEEBOT_CSRF_COOKIE_NAME", "peteeebot_csrf") or "peteeebot_csrf")


def csrf_header_name() -> str:
    return CSRF_HEADER_NAME


def session_cookie_samesite() -> str:
    candidate = str(get_env("PETEEEBOT_SESSION_COOKIE_SAMESITE", "lax") or "lax").strip().lower()
    return candidate if candidate in {"lax", "strict", "none"} else "lax"


def session_cookie_secure() -> bool:
    configured = getattr(settings, "PETEEEBOT_SESSION_COOKIE_SECURE", None)
    if configured is not None:
        return bool(configured)

    environment = str(get_env("ENVIRONMENT", "development") or "development").strip().lower()
    return environment not in {"dev", "development", "local", "test", "testing"}


def _cookie_domain() -> str | None:
    value = get_env("PETEEEBOT_SESSION_COOKIE_DOMAIN", None)
    candidate = str(value).strip() if value else ""
    return candidate or None


def _request_cookie(request: Request, name: str) -> str | None:
    cookies = getattr(request, "cookies", None)
    if isinstance(cookies, dict):
        value = cookies.get(name)
        return str(value) if value else None

    headers = getattr(request, "headers", {}) or {}
    raw_cookie = headers.get("cookie") or headers.get("Cookie") or ""
    for part in str(raw_cookie).split(";"):
        cookie_name, separator, value = part.strip().partition("=")
        if separator and cookie_name == name and value:
            return value
    return None


def session_token_from_request(request: Request) -> str | None:
    return _request_cookie(request, session_cookie_name())


def _header_value(request: Request, name: str) -> str | None:
    headers = getattr(request, "headers", {}) or {}
    if name in headers:
        return str(headers[name])

    lower_name = name.lower()
    for key, value in headers.items():
        if str(key).lower() == lower_name:
            return str(value)
    return None


def generate_csrf_token(session_token: str) -> str:
    nonce = secrets.token_urlsafe(32)
    digest = hmac.new(
        session_token.encode("utf-8"),
        nonce.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{nonce}.{digest}"


def _valid_csrf_token(session_token: str, csrf_token: str) -> bool:
    nonce, separator, digest = str(csrf_token or "").partition(".")
    if not separator or not nonce or not digest:
        return False
    expected = hmac.new(
        session_token.encode("utf-8"),
        nonce.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(digest, expected)


def csrf_token_from_request(request: Request) -> str | None:
    header_token = _header_value(request, CSRF_HEADER_NAME)
    cookie_token = _request_cookie(request, csrf_cookie_name())
    if not header_token or not cookie_token:
        return None
    if not hmac.compare_digest(str(header_token), str(cookie_token)):
        return None
    return str(header_token)


def set_session_cookies(response, session_token: str, csrf_token: str) -> None:
    cookie_kwargs = {
        "path": "/",
        "domain": _cookie_domain(),
        "secure": session_cookie_secure(),
        "samesite": session_cookie_samesite(),
    }
    set_cookie = getattr(response, "set_cookie", None)
    if not callable(set_cookie):
        return

    set_cookie(
        key=session_cookie_name(),
        value=session_token,
        httponly=True,
        **cookie_kwargs,
    )
    set_cookie(
        key=csrf_cookie_name(),
        value=csrf_token,
        httponly=False,
        **cookie_kwargs,
    )


def clear_session_cookies(response) -> None:
    cookie_kwargs = {
        "path": "/",
        "domain": _cookie_domain(),
        "secure": session_cookie_secure(),
        "samesite": session_cookie_samesite(),
    }
    delete_cookie = getattr(response, "delete_cookie", None)
    if callable(delete_cookie):
        delete_cookie(key=session_cookie_name(), httponly=True, **cookie_kwargs)
        delete_cookie(key=csrf_cookie_name(), httponly=False, **cookie_kwargs)


def configured_webhook_secret() -> bytes:
    secret = _secret_to_str(getattr(settings, "GITHUB_WEBHOOK_SECRET", None)).strip()
    if not secret:
        raise HTTPException(status_code=503, detail="GITHUB_WEBHOOK_SECRET is not configured")
    return secret.encode("utf-8")


def configured_deploy_script_path() -> Path:
    raw_path = getattr(settings, "DEPLOY_SCRIPT_PATH", None)
    deploy_path = Path(str(raw_path)).expanduser() if raw_path else None
    if deploy_path is None or not str(deploy_path).strip():
        raise HTTPException(status_code=503, detail="DEPLOY_SCRIPT_PATH is not configured")
    if not deploy_path.exists():
        raise HTTPException(status_code=500, detail=f"Deploy script not found: {deploy_path}")
    return deploy_path


def configured_deploy_dispatch_command(job_id: str) -> list[str]:
    """Build the bounded systemd command for an independent deployment unit."""

    # Fail at request time if the independent worker would have no deploy entrypoint.
    configured_deploy_script_path()
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", job_id):
        raise HTTPException(status_code=500, detail="Generated deployment job ID is not systemd-safe")
    template = str(getattr(settings, "PETEEEBOT_DEPLOY_UNIT_TEMPLATE", "") or "")
    if template != "peteeebot-deploy@.service":
        raise HTTPException(status_code=503, detail="PETEEEBOT_DEPLOY_UNIT_TEMPLATE is invalid")
    dispatch_bin = str(settings.PETEEEBOT_DEPLOY_DISPATCH_BIN)
    return [
        str(getattr(settings, "SUDO_BIN", "sudo")),
        "-n",
        dispatch_bin,
        job_id,
    ]


def pete_cli_command(*args: str) -> list[str]:
    """Run the installed CLI with the API interpreter, even under systemd."""
    raw_path = get_env("PETEEEBOT_CLI_BIN", None)
    if raw_path and str(raw_path) != "pete":
        return [str(Path(str(raw_path)).expanduser()), *args]
    # Starting uvicorn by absolute path does not activate its venv on PATH.
    # Keep the venv interpreter path intact and isolate imports from the cwd.
    return [sys.executable, "-I", "-m", "pete_e.cli.messenger", *args]


def get_dal() -> PostgresDal:
    global _dal
    if _dal is None:
        _dal = PostgresDal()
    return _dal


def operator_today() -> date:
    try:
        timezone = ZoneInfo(str(getattr(settings, "USER_TIMEZONE", "Europe/London")))
    except ZoneInfoNotFoundError:
        return date.today()
    return datetime.now(timezone).date()


@contextmanager
def trace_trends(source: str):
    with trend_timing.capture() as timings:
        try:
            yield timings
        finally:
            log_utils.log_event(
                event="trends_reads", source=source, timings=timings.report(),
            )


def warm_trends(user: AuthUser) -> None:
    """Optional read after the response. Do not enqueue a durable operation."""
    try:
        today = operator_today()
        with trace_trends("warmup"), trend_timing.measure("history", stage=True):
            get_metrics_service().health_history_for_profile(
                today - timedelta(days=DEFAULT_CHART_DAYS - 1), today,
                principal=AuthenticatedPrincipal.for_user(user), warm=True,
            )
    except Exception:
        log_utils.log_event(event="trends_warmup", outcome="unavailable", level="WARNING")


def get_metrics_service() -> MetricsService:
    global _metrics_service
    if _metrics_service is None:
        _metrics_service = provide_metrics_service(
            dal=get_dal(),
            profile_service=get_profile_service(),
        )
    return _metrics_service


def get_nutrition_service() -> NutritionService:
    global _nutrition_service
    if _nutrition_service is None:
        _nutrition_service = NutritionService(get_dal())
    return _nutrition_service


def get_plan_service() -> PlanService:
    global _plan_service
    if _plan_service is None:
        _plan_service = PlanService(get_dal())
    return _plan_service


def get_status_service() -> StatusService:
    global _status_service
    if _status_service is None:
        _status_service = StatusService(get_dal())
    return _status_service


def get_user_service() -> UserService:
    global _user_service
    if _user_service is None:
        dal = get_dal()
        _user_service = UserService(PostgresUserRepository(pool=dal.pool))
    return _user_service


def get_profile_service() -> ProfileService:
    global _profile_service
    if _profile_service is None:
        dal = get_dal()
        _profile_service = ProfileService(PostgresProfileRepository(pool=dal.pool))
    return _profile_service


def get_job_service() -> ApplicationJobService:
    global _job_service
    if _job_service is None:
        with _job_service_lock:
            if _job_service is None:
                dal = get_dal()
                _job_service = ApplicationJobService(
                    PostgresApplicationJobRepository(pool=dal.pool),
                    lease_seconds=settings.PETEEEBOT_JOB_LEASE_SECONDS,
                    heartbeat_interval_seconds=settings.PETEEEBOT_JOB_HEARTBEAT_SECONDS,
                    recovery_interval_seconds=settings.PETEEEBOT_JOB_RECOVERY_SECONDS,
                )
    return _job_service


def prepare_profile_command(request, operation, parameters, payload=None):
    from pete_e.application.profile_commands import prepare_command
    principal = request.state.auth_principal
    from pete_e.application.exceptions import BadRequestError
    values = payload or {}
    slug = values.get("profile", request.query_params.get("profile"))
    key = values.get("request_key", request.headers.get("Idempotency-Key"))
    profile_id = values.get("profile_id")
    if (("profile" in values or slug is not None) and (not isinstance(slug, str) or not slug.strip())) or (
        "profile_id" in values and (type(profile_id) is not int or profile_id < 1)
    ) or ("profile" in values and request.query_params.get("profile", slug) != slug):
        raise BadRequestError("Invalid profile selection", code="invalid_profile")
    if (("request_key" in values or key is not None) and (not isinstance(key, str) or not key)) or (
        "request_key" in values and request.headers.get("Idempotency-Key", key) != key
    ):
        raise BadRequestError("Invalid command identity", code="invalid_command_identity")
    target = prepare_command(
        principal=principal, operation=operation, parameters=parameters,
        profile_slug=slug,
        profile_id=profile_id,
        request_key=key,
    )
    request.state.command_target = target
    return target


def get_morning_report_operation() -> MorningReportOperation:
    """Build a fresh operation at the synchronous callback boundary."""

    from pete_e.application.composition import provide_morning_report_operation
    from pete_e.application.orchestrator import Orchestrator

    orchestrator = Orchestrator()
    return provide_morning_report_operation(
        summary_builder=orchestrator,
        telegram_client=orchestrator.telegram_client,
    )


def get_message_preview_service() -> MessagePreviewService:
    """Build a fresh preview service at the asynchronous callback boundary."""

    from pete_e.application.composition import provide_message_preview_service
    from pete_e.application.orchestrator import Orchestrator

    orchestrator = Orchestrator()
    return provide_message_preview_service(
        summary_builder=orchestrator,
        trainer_builder=orchestrator,
        weekly_builder=orchestrator.weekly_plan_message_builder,
    )


def get_edge_security_repository() -> PostgresEdgeSecurityRepository:
    global _edge_security_repository
    if _edge_security_repository is None:
        with _edge_security_repository_lock:
            if _edge_security_repository is None:
                dal = get_dal()
                _edge_security_repository = PostgresEdgeSecurityRepository(pool=dal.pool)
    return _edge_security_repository


def get_github_delivery_ledger() -> GitHubDeliveryLedger:
    """Compose the GitHub delivery application port with PostgreSQL persistence."""

    return get_edge_security_repository()


def shutdown_job_service() -> None:
    """Stop the lazily-created background job service during API shutdown."""

    global _job_service
    with _job_service_lock:
        if _job_service is not None:
            _job_service.close(wait=False)
            _job_service = None


def _request_method(request: Request) -> str:
    return str(getattr(request, "method", "GET") or "GET").upper()


def _request_path(request: Request) -> str | None:
    scope = getattr(request, "scope", None)
    if isinstance(scope, dict) and scope.get("path"):
        return str(scope["path"])

    url = getattr(request, "url", None)
    path = getattr(url, "path", None)
    if path:
        return str(path)

    path = getattr(request, "path", None)
    return str(path) if path else None


def _normalize_api_path(path: str | None) -> str | None:
    if not path:
        return None
    candidate = str(path).strip() or "/"
    if candidate.startswith("/api/v1/"):
        return candidate[len("/api/v1") :]
    if candidate == "/api/v1":
        return "/"
    return candidate


def _is_machine_api_key_path(request: Request) -> bool:
    path = _normalize_api_path(_request_path(request))
    if path is None:
        return True
    if path in MACHINE_API_KEY_EXACT_PATHS:
        return True
    return any(path.startswith(prefix) for prefix in MACHINE_API_KEY_PREFIX_PATHS)


def mark_authenticated_request(request: Request, principal: AuthenticatedPrincipal) -> None:
    state = getattr(request, "state", None)
    if state is None:
        return
    scheme = principal.auth_scheme
    user = principal.user
    setattr(state, "auth_scheme", scheme)
    setattr(state, "auth_principal", principal)
    fields: dict[str, Any] = {"auth_scheme": scheme}
    if user is not None:
        setattr(state, "auth_user", user)
        fields.update(
            {
                "user_id": user.id,
                "username": user.username,
                "roles": list(user.roles),
            }
        )
    if scheme == "session":
        fields["session_id"] = session_fingerprint(session_token_from_request(request))
    bind_log_context(**fields)


def current_user_from_session(request: Request) -> AuthUser | None:
    token = session_token_from_request(request)
    if not token:
        return None

    user = get_user_service().validate_session_token(token)
    if user is not None:
        mark_authenticated_request(request, AuthenticatedPrincipal.for_user(user))
    return user


def enforce_csrf_for_session(request: Request, session_token: str | None = None) -> None:
    token = session_token or session_token_from_request(request)
    csrf_token = csrf_token_from_request(request)
    if not token or not csrf_token:
        raise HTTPException(
            status_code=403,
            detail={"code": "csrf_required", "message": "Missing CSRF token"},
        )
    if not _valid_csrf_token(token, csrf_token):
        raise HTTPException(
            status_code=403,
            detail={"code": "csrf_invalid", "message": "Invalid CSRF token"},
        )


def require_browser_user(request: Request, *, require_csrf: bool = False) -> AuthUser:
    token = session_token_from_request(request)
    if not token:
        raise HTTPException(status_code=401, detail="Authentication required")

    user = get_user_service().validate_session_token(token)
    if user is None:
        raise HTTPException(status_code=401, detail="Invalid or expired session")
    if require_csrf:
        enforce_csrf_for_session(request, token)

    mark_authenticated_request(request, AuthenticatedPrincipal.for_user(user))
    return user


def require_role(request: Request, role: RoleName | str, *, require_csrf: bool = False) -> AuthUser:
    user = require_browser_user(request, require_csrf=require_csrf)
    if not _user_satisfies_role(user, normalize_role(str(role))):
        raise HTTPException(status_code=403, detail="Insufficient role")
    return user


def _user_satisfies_role(user: AuthUser, role: RoleName) -> bool:
    if role == ROLE_READ_ONLY:
        return True
    if role == ROLE_OPERATOR:
        return user.can_operate
    if role == ROLE_OWNER:
        return user.is_owner
    return user.has_role(role)


def validate_api_key(
    request: Request,
    x_api_key: str | None = Header(None),
    *,
    required_session_role: RoleName | str = ROLE_READ_ONLY,
) -> AuthenticatedPrincipal:
    key = x_api_key
    if key:
        if not _is_machine_api_key_path(request):
            raise HTTPException(status_code=403, detail="API key is not accepted for this endpoint")
        if hmac.compare_digest(key, configured_api_key()):
            principal = AuthenticatedPrincipal.for_machine(
                "primary-api-key", auth_scheme="api_key",
                scopes=(PROFILE_READ_ALL_SCOPE, GLOBAL_COMMAND_SCOPE),
            )
            mark_authenticated_request(request, principal)
            return principal
        raise HTTPException(status_code=401, detail="Invalid or missing API key")

    token = session_token_from_request(request)
    if token:
        user = get_user_service().validate_session_token(token)
        if user is not None:
            required_role = normalize_role(str(required_session_role))
            if not _user_satisfies_role(user, required_role):
                raise HTTPException(status_code=403, detail="Insufficient role")
            if _request_method(request) not in SAFE_HTTP_METHODS:
                enforce_csrf_for_session(request, token)
            principal = AuthenticatedPrincipal.for_user(user)
            mark_authenticated_request(request, principal)
            return principal

    raise HTTPException(status_code=401, detail="Invalid or missing API key")


def reset_login_attempts() -> None:
    """Reset only the cached repository handle; durable state is never erased here."""

    global _edge_security_repository
    with _edge_security_repository_lock:
        _edge_security_repository = None


def _login_rate_limit_rules(request: Request, login: str) -> tuple[RateLimitRule, ...]:
    normalized_login = normalize_login(login) or "<blank>"
    client = client_identity(request)
    max_attempts = DEFAULT_LOGIN_RATE_LIMIT_MAX_ATTEMPTS
    common = {
        "window_seconds": DEFAULT_LOGIN_RATE_LIMIT_WINDOW_SECONDS,
        "lockout_seconds": DEFAULT_LOGIN_LOCKOUT_SECONDS,
    }
    return (
        RateLimitRule(
            scope="login:account",
            subject=normalized_login,
            max_requests=max_attempts,
            backoff_base_seconds=DEFAULT_LOGIN_BACKOFF_BASE_SECONDS,
            **common,
        ),
        RateLimitRule(
            scope="login:account-client",
            subject=f"{normalized_login}\0{client}",
            max_requests=max_attempts,
            backoff_base_seconds=DEFAULT_LOGIN_BACKOFF_BASE_SECONDS,
            **common,
        ),
        RateLimitRule(
            scope="login:client",
            subject=client,
            max_requests=max_attempts * 4,
            backoff_base_seconds=0.0,
            **common,
        ),
    )


def _raise_login_throttle(code: str, message: str, retry_after: int) -> None:
    raise _http_exception(
        status_code=429,
        detail={
            "code": code,
            "message": message,
            "retry_after_seconds": retry_after,
        },
        headers={"Retry-After": str(retry_after)},
    )


def _edge_repository_or_503() -> PostgresEdgeSecurityRepository:
    try:
        return get_edge_security_repository()
    except Exception as exc:
        raise _http_exception(
            status_code=503,
            detail={
                "code": "security_control_unavailable",
                "message": "Security control storage is unavailable",
            },
        ) from exc


def _raise_rate_limit_decision(decision: RateLimitDecision, *, operation: str | None = None) -> None:
    if decision.code == "login_locked":
        _raise_login_throttle(
            "login_locked",
            "Login temporarily locked",
            decision.retry_after_seconds,
        )
    if decision.code == "login_backoff":
        _raise_login_throttle(
            "login_backoff",
            "Login retry backoff active",
            decision.retry_after_seconds,
        )
    raise _http_exception(
        status_code=429,
        detail={
            "code": "rate_limited",
            "message": f"Rate limit exceeded for {operation or 'request'}",
            "operation": operation,
            "retry_after_seconds": decision.retry_after_seconds,
        },
        headers={"Retry-After": str(decision.retry_after_seconds)},
    )


def enforce_login_attempt_allowed(request: Request, login: str) -> None:
    try:
        decision = _edge_repository_or_503().check_rate_limits(
            _login_rate_limit_rules(request, login)
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise _http_exception(
            503,
            {"code": "security_control_unavailable", "message": "Security control storage is unavailable"},
        ) from exc
    if decision is not None:
        _raise_rate_limit_decision(decision)


def record_login_failure(request: Request, login: str) -> None:
    try:
        decision = _edge_repository_or_503().record_failures(
            _login_rate_limit_rules(request, login)
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise _http_exception(
            503,
            {"code": "security_control_unavailable", "message": "Security control storage is unavailable"},
        ) from exc
    if decision is not None:
        _raise_rate_limit_decision(decision)


def record_login_success(request: Request, login: str) -> None:
    rules = _login_rate_limit_rules(request, login)
    try:
        # Retain the broad client bucket so one valid account cannot erase abuse
        # accumulated against many accounts from the same client.
        _edge_repository_or_503().clear_rate_limits(rules[:2])
    except HTTPException:
        raise
    except Exception as exc:
        raise _http_exception(
            503,
            {"code": "security_control_unavailable", "message": "Security control storage is unavailable"},
        ) from exc


def _client_identity(request: Request) -> str:
    """Compatibility alias for the centralized client-identity resolver."""

    return client_identity(request)


def reset_command_rate_limits() -> None:
    """Reset only the cached repository handle; durable counters remain intact."""

    reset_login_attempts()


def _authenticated_rate_limit_subject(request: Request) -> str:
    state = getattr(request, "state", None)
    user = getattr(state, "auth_user", None)
    if isinstance(user, AuthUser):
        return f"user:{user.id}"
    scheme = str(getattr(state, "auth_scheme", "") or "")
    if scheme == "api_key":
        principal = getattr(state, "auth_principal", None)
        if getattr(principal, "machine_client_id", None) == "chatgpt-coach":
            return "chatgpt-coach"
        if getattr(principal, "machine_client_id", None) == "chatgpt-nutrition":
            return "chatgpt-nutrition"
        return "machine-api-key"
    if scheme == "github_webhook_hmac":
        repository_id = getattr(settings, "PETEEEBOT_GITHUB_REPOSITORY_ID", None)
        return f"github-repository:{repository_id or 'unconfigured'}"
    return f"unauthenticated:{client_identity(request)}"


def enforce_command_rate_limit(
    request: Request,
    operation: str,
    *,
    max_requests: int = DEFAULT_COMMAND_RATE_LIMIT_MAX_REQUESTS,
    window_seconds: float = DEFAULT_COMMAND_RATE_LIMIT_WINDOW_SECONDS,
) -> None:
    if max_requests <= 0 or window_seconds <= 0:
        return

    multiplier = int(getattr(settings, "PETEEEBOT_COMMAND_RATE_LIMIT_GLOBAL_MULTIPLIER", 5) or 5)
    rules = (
        RateLimitRule(
            scope=f"command:{operation}:client",
            subject=client_identity(request),
            max_requests=max_requests,
            window_seconds=window_seconds,
        ),
        RateLimitRule(
            scope=f"command:{operation}:account",
            subject=_authenticated_rate_limit_subject(request),
            max_requests=max_requests,
            window_seconds=window_seconds,
        ),
        RateLimitRule(
            scope=f"command:{operation}:global",
            subject="*",
            max_requests=max_requests * max(1, multiplier),
            window_seconds=window_seconds,
        ),
    )
    try:
        decision = _edge_repository_or_503().consume_rate_limits(rules)
    except HTTPException:
        raise
    except Exception as exc:
        raise _http_exception(
            503,
            {"code": "security_control_unavailable", "message": "Security control storage is unavailable"},
        ) from exc
    if decision is not None:
        _raise_rate_limit_decision(decision, operation=operation)


def audit_command_event(
    request: Request,
    *,
    command: str,
    outcome: str,
    summary: Mapping[str, Any] | None = None,
    level: str = "INFO",
) -> None:
    state = getattr(request, "state", None)
    user = getattr(state, "auth_user", None)
    auth_scheme = getattr(state, "auth_scheme", None)
    job_id = getattr(state, "job_id", None)
    request_id = get_or_create_correlation_id(request)
    correlation_id = request_id
    user_summary = {}
    if isinstance(user, AuthUser):
        user_summary = {
            "user_id": user.id,
            "username": user.username,
            "roles": list(user.roles),
        }

    try:
        recorder = getattr(get_job_service(), "record_command_event", None)
        if callable(recorder):
            recorder(
                request_id=request_id,
                correlation_id=correlation_id,
                job_id=job_id,
                requester=user if isinstance(user, AuthUser) else None,
                auth_scheme=auth_scheme,
                command=command,
                outcome=outcome,
                summary=summary or {},
                client_identity=_client_identity(request),
            )
    except Exception as exc:
        log_utils.log_checkpoint(
            checkpoint="operator_command_audit_persist",
            outcome="failed",
            correlation={
                "command": command,
                "request_id": request_id,
                "correlation_id": correlation_id,
                "job_id": job_id,
            },
            summary={"error": str(exc)},
            level="ERROR",
            tag="AUDIT",
        )

    log_utils.log_checkpoint(
        checkpoint="operator_command",
        outcome=outcome,
        correlation={
            "command": command,
            "auth_scheme": auth_scheme,
            "client": _client_identity(request),
            "request_id": request_id,
            "correlation_id": correlation_id,
            "job_id": job_id,
            "session_id": session_fingerprint(session_token_from_request(request)),
            **user_summary,
        },
        summary=summary or {},
        level=level,
        tag="AUDIT",
    )


def new_job_id(operation: str) -> str:
    safe_operation = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "-" for ch in operation.lower()).strip("-")
    return f"{safe_operation or 'job'}-{uuid.uuid4().hex[:12]}"


def prepare_job_context(request: Request | None, operation: str) -> str:
    job_id = new_job_id(operation)
    if request is not None and getattr(request, "state", None) is not None:
        setattr(request.state, "job_id", job_id)
    bind_log_context(job_id=job_id, component="job")
    return job_id


def _log_job_event(
    *,
    operation: str,
    job_id: str,
    outcome: str,
    level: str = "INFO",
    summary: Mapping[str, Any] | None = None,
) -> None:
    log_utils.log_event(
        event="background_job",
        message=f"job {operation} {outcome}",
        tag="JOB",
        level=level,
        operation=operation,
        job_id=job_id,
        outcome=outcome,
        summary=summary or {},
    )


def _job_outcome_from_result(result: Any) -> str:
    return "failed" if getattr(result, "success", True) is False else "succeeded"


def _run_job_callback(operation: str, job_id: str, callback: Callable[[], T]) -> T:
    _log_job_event(operation=operation, job_id=job_id, outcome="started")
    started = time.perf_counter()
    try:
        result = callback()
    except Exception as exc:
        duration_seconds = time.perf_counter() - started
        observability.record_job_completed(
            operation=operation,
            outcome="failed",
            duration_seconds=duration_seconds,
        )
        alerts.record_operation_outcome(
            operation=operation,
            outcome="failed",
            job_id=job_id,
            context={"error": str(exc), "duration_ms": round(duration_seconds * 1000, 2)},
        )
        _log_job_event(
            operation=operation,
            job_id=job_id,
            outcome="failed",
            level="ERROR",
            summary={"duration_ms": round(duration_seconds * 1000, 2), "error": str(exc)},
        )
        raise
    duration_seconds = time.perf_counter() - started
    outcome = _job_outcome_from_result(result)
    observability.record_job_completed(
        operation=operation,
        outcome=outcome,
        duration_seconds=duration_seconds,
    )
    alerts.record_operation_outcome(
        operation=operation,
        outcome=outcome,
        job_id=job_id,
        context={"duration_ms": round(duration_seconds * 1000, 2)},
    )
    _log_job_event(
        operation=operation,
        job_id=job_id,
        outcome=outcome,
        level="INFO" if outcome == "succeeded" else "ERROR",
        summary={"duration_ms": round(duration_seconds * 1000, 2)},
    )
    return result


def _operation_conflict(exc: OperationInProgress) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "code": "operation_in_progress",
            "message": str(exc),
            "requested_operation": exc.requested_operation,
            "active_operation": exc.active_operation,
        },
    )


def run_guarded_high_risk_operation(
    operation: str,
    callback: Callable[[], T],
    *,
    timeout_seconds: float | None = None,
    job_id: str | None = None,
) -> T:
    job_id = job_id or new_job_id(operation)
    if timeout_seconds is None or timeout_seconds <= 0:
        token = bind_log_context(job_id=job_id, component="job")
        try:
            return high_risk_operation_guard.run(
                operation,
                lambda: _run_job_callback(operation, job_id, callback),
            )
        except OperationInProgress as exc:
            raise _operation_conflict(exc) from exc
        finally:
            reset_log_context(token)

    try:
        high_risk_operation_guard.acquire(operation)
    except OperationInProgress as exc:
        raise _operation_conflict(exc) from exc

    parent_token = bind_log_context(job_id=job_id, component="job")
    worker_context = contextvars.copy_context()
    reset_log_context(parent_token)

    def _run_and_release() -> T:
        try:
            return _run_job_callback(operation, job_id, callback)
        finally:
            high_risk_operation_guard.release()

    future = _command_executor.submit(worker_context.run, _run_and_release)
    started = time.perf_counter()
    try:
        return future.result(timeout=timeout_seconds)
    except concurrent.futures.TimeoutError as exc:
        observability.record_job_completed(
            operation=operation,
            outcome="timeout",
            duration_seconds=time.perf_counter() - started,
        )
        alerts.record_operation_outcome(
            operation=operation,
            outcome="timeout",
            job_id=job_id,
            context={"timeout_seconds": timeout_seconds},
        )
        _log_job_event(
            operation=operation,
            job_id=job_id,
            outcome="timeout",
            level="ERROR",
            summary={"timeout_seconds": timeout_seconds},
        )
        raise HTTPException(
            status_code=504,
            detail={
                "code": "command_timeout",
                "message": f"{operation} exceeded {timeout_seconds:g}s timeout",
                "operation": operation,
                "timeout_seconds": timeout_seconds,
            },
        ) from exc


def start_guarded_high_risk_process(
    operation: str,
    command: list[str],
    *,
    timeout_seconds: float | None = DEFAULT_PROCESS_TIMEOUT_SECONDS,
    job_id: str | None = None,
) -> subprocess.Popen:
    job_id = job_id or new_job_id(operation)
    try:
        high_risk_operation_guard.acquire(operation)
    except OperationInProgress as exc:
        raise _operation_conflict(exc) from exc

    try:
        _log_job_event(
            operation=operation,
            job_id=job_id,
            outcome="started",
            summary={"command": command[:1]},
        )
        process = subprocess.Popen(command)
    except Exception:
        observability.record_job_completed(
            operation=operation,
            outcome="failed",
            duration_seconds=0.0,
        )
        alerts.record_operation_outcome(operation=operation, outcome="failed", job_id=job_id)
        high_risk_operation_guard.release()
        raise

    def _release_when_finished() -> None:
        started = time.perf_counter()
        try:
            try:
                if timeout_seconds is None or timeout_seconds <= 0:
                    return_code = process.wait()
                else:
                    return_code = process.wait(timeout=timeout_seconds)
                outcome = "succeeded" if return_code == 0 else "failed"
                duration_seconds = time.perf_counter() - started
                observability.record_job_completed(
                    operation=operation,
                    outcome=outcome,
                    duration_seconds=duration_seconds,
                )
                alerts.record_operation_outcome(
                    operation=operation,
                    outcome=outcome,
                    job_id=job_id,
                    context={"return_code": return_code, "duration_ms": round(duration_seconds * 1000, 2)},
                )
                _log_job_event(
                    operation=operation,
                    job_id=job_id,
                    outcome=outcome,
                    level="INFO" if return_code == 0 else "ERROR",
                    summary={
                        "return_code": return_code,
                        "duration_ms": round(duration_seconds * 1000, 2),
                    },
                )
            except TypeError:
                return_code = process.wait()
                outcome = "succeeded" if return_code == 0 else "failed"
                observability.record_job_completed(
                    operation=operation,
                    outcome=outcome,
                    duration_seconds=time.perf_counter() - started,
                )
                alerts.record_operation_outcome(
                    operation=operation,
                    outcome=outcome,
                    job_id=job_id,
                    context={"return_code": return_code},
                )
                _log_job_event(
                    operation=operation,
                    job_id=job_id,
                    outcome=outcome,
                    level="INFO" if return_code == 0 else "ERROR",
                    summary={"return_code": return_code},
                )
            except subprocess.TimeoutExpired:
                terminate = getattr(process, "terminate", None)
                if callable(terminate):
                    terminate()
                try:
                    process.wait(timeout=10)
                except Exception:
                    kill = getattr(process, "kill", None)
                    if callable(kill):
                        kill()
                    process.wait()
                _log_job_event(
                    operation=operation,
                    job_id=job_id,
                    outcome="timeout",
                    level="ERROR",
                    summary={"timeout_seconds": timeout_seconds},
                )
                observability.record_job_completed(
                    operation=operation,
                    outcome="timeout",
                    duration_seconds=time.perf_counter() - started,
                )
                alerts.record_operation_outcome(
                    operation=operation,
                    outcome="timeout",
                    job_id=job_id,
                    context={"timeout_seconds": timeout_seconds},
                )
        finally:
            high_risk_operation_guard.release()

    worker_context = contextvars.copy_context()
    threading.Thread(
        target=lambda: worker_context.run(_release_when_finished),
        name=f"{operation}-guard-release",
        daemon=True,
    ).start()
    return process
