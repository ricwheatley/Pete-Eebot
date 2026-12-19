from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from hashlib import sha256
import os
import re
import sys
from typing import Any, Callable
from urllib.parse import quote
from uuid import UUID

import fastapi
from fastapi import HTTPException, Request
from jinja2 import Environment, PackageLoader, select_autoescape
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse

from pete_e.application.trend_history import CHART_WINDOWS, DEFAULT_CHART_DAYS, HISTORY_DAYS
from pete_e.api_routes import dependencies
from pete_e.api_routes.dependencies import operator_today as _operator_today
from pete_e.api_errors import get_or_create_correlation_id
from pete_e.api_routes.dependencies import current_user_from_session, require_browser_user, require_role
from pete_e.application.exceptions import ApplicationError, ForbiddenError
from pete_e.application import release_diagnostics, telegram_setup, usage_report
from pete_e.application.apple_dropbox_ingest import run_apple_health_ingest
from pete_e.application.message_preview import (
    MessagePreviewResult,
    MessageType,
)
from pete_e.application.morning_report import MorningReportResult
from pete_e.application.retired_programming import (
    LEGACY_PLAN_WEEKS,
    retired,
    retired_error,
    validate_legacy_weeks,
)
from pete_e.application.sync import run_sync_with_retries, run_withings_only_with_retries
from pete_e.application.web_console import WebConsoleReadModel
from pete_e.cli.status import DEFAULT_TIMEOUT_SECONDS
from pete_e.domain.auth import AuthenticatedPrincipal, AuthUser, ROLE_OPERATOR, ROLE_OWNER, ROLE_READ_ONLY, RoleName
from pete_e.domain.daily_sync import AppleHealthIngestResult
from pete_e.package_resources import package_resource, package_resource_directory

router = fastapi.APIRouter()

TEMPLATE_DIR = package_resource("templates")
STATIC_DIR = package_resource_directory("static")
COMMAND_CONFIRMATIONS = {
    "telegram_link": "LINK TELEGRAM",
    "sync": "RUN SYNC",
    "jefit_sync": "SYNC JEFIT",
    "withings_sync": "RUN WITHINGS SYNC",
    "apple_ingest": "RUN APPLE INGEST",
    "plan": "GENERATE PLAN",
    "message_resend": "RESEND MESSAGE",
    "morning_report_send": "SEND MORNING REPORT",
    "sunday_review": "RUN SUNDAY REVIEW",
    "lets_begin": "BEGIN STRENGTH TEST",
    "deploy": "RUN DEPLOY",
}
MESSAGE_TYPES = {message_type.value for message_type in MessageType}
_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_LOGIN_CREDENTIAL_QUERY_KEYS = {
    "email",
    "login",
    "mfa_code",
    "password",
    "recovery_code",
    "totp_code",
    "username",
}


def _display_datetime(value: Any, default: str = "") -> str:
    if value is None:
        return default
    if isinstance(value, datetime):
        return value.strftime("%d/%m/%Y %H:%M:%S")
    if isinstance(value, date):
        return value.strftime("%d/%m/%Y")

    text = str(value).strip()
    if not text:
        return default
    if _DATE_ONLY_RE.fullmatch(text):
        try:
            return date.fromisoformat(text).strftime("%d/%m/%Y")
        except ValueError:
            return text

    candidate = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return text
    return parsed.strftime("%d/%m/%Y %H:%M:%S")


def _safe_next_path(value: Any) -> str:
    text = str(value or "/console").strip() or "/console"
    if not text.startswith("/") or text.startswith("//"):
        return "/console"
    return text
    """Perform safe next path."""

_templates = Environment(
    loader=PackageLoader("pete_e", "templates"),
    autoescape=select_autoescape(("html", "xml")),
)
_templates.filters["display_datetime"] = _display_datetime
_templates.filters["usd"] = usage_report.usd
PETE_POSES = (
    "curl", "overhead-press", "goblet-squat", "deadlift",
    "bench-press", "pull-up", "back-squat", "double-biceps",
)

# Hash the installed assets once per service start. An unchanged file keeps its
# browser cache entry even when the other asset changes in a release.
CONSOLE_ASSETS = {
    ext: f"/static/{name}?v={sha256((STATIC_DIR / name).read_bytes()).hexdigest()[:16]}"
    for ext, name in (
        ("trends_js", "trends.js"), ("network_css", "network.css"), ("network_js", "network.js"),
        ("usage_css", "usage.css"), ("css", "operator_console.css"), ("js", "operator_console.js"), ("theme", "theme.js"),
        ("measurements_css", "measurements.css"), ("measurements_js", "measurements.js"),
        ("manifest", "pete.webmanifest"), ("products", "products.js"), ("food_js", "food.js"), ("food_css", "food.css"),
        ("talk_js", "talk.js"), ("talk_css", "talk.css"), ("photo", "food_photo.js"),
        *((pose, f"pete-{pose}.webp") for pose in PETE_POSES),
        ("touch", "apple-touch-icon.png"), ("small", "favicon-16.png"), ("large", "favicon-32.png"),
    )
}
_templates.globals["console_assets"] = CONSOLE_ASSETS


@dataclass(frozen=True)
class NavItem:
    key: str
    label: str
    href: str
    min_role: RoleName


PRIMARY_NAV: tuple[NavItem, ...] = (
    NavItem("dashboard", "Today", "/console", ROLE_READ_ONLY),
    NavItem("talk", "Pete", "/console/talk", ROLE_OPERATOR),
    NavItem("nutrition", "Nutrition", "/console/nutrition", ROLE_READ_ONLY),
    NavItem("plan", "Plan", "/console/plan", ROLE_READ_ONLY),
    NavItem("trends", "Trends", "/console/trends", ROLE_READ_ONLY),
    NavItem("account", "Account", "/console/account", ROLE_READ_ONLY),
)

ACCOUNT_TOOLS: tuple[NavItem, ...] = (
    NavItem("telegram", "Telegram delivery", "/console/telegram-delivery", ROLE_OWNER),
    NavItem("release", "Release checks", "/console/release", ROLE_OWNER),
    NavItem("status", "Status", "/console/status", ROLE_OWNER),
    NavItem("logs", "Logs", "/console/logs", ROLE_OWNER),
    NavItem("alerts", "Alerts", "/console/alerts", ROLE_OWNER),
    NavItem("scheduler", "Scheduler", "/console/scheduler", ROLE_OWNER),
    NavItem("jobs", "Jobs", "/console/jobs", ROLE_OPERATOR),
    NavItem("history", "History", "/console/history", ROLE_OWNER),
    NavItem("operations", "Operations", "/console/operations", ROLE_OPERATOR),
    NavItem("maintenance", "Maintenance", "/console/maintenance", ROLE_OWNER),
    NavItem("security", "Security", "/console/security", ROLE_OPERATOR),
    NavItem("admin", "Admin", "/console/admin", ROLE_OWNER),
)

PAGE_CONTENT: dict[str, dict[str, object]] = {
    "dashboard": {"title": "Today"},
    "talk": {"title": "Talk to Pete"},
    "usage": {"title": "AI usage"},
    "account": {"title": "Account"},
    "telegram": {"title": "Telegram delivery"},
    "release": {"title": "Release checks"},
    "status": {
        "title": "System Status",
        "eyebrow": "Health",
        "summary": "Service health, sync freshness, and integration checks.",
        "panels": [
            {"title": "Checks", "body": "No health check results loaded."},
            {"title": "Sync Freshness", "body": "No source freshness data loaded."},
        ],
    },
    "plan": {
        "title": "Current Plan",
        "eyebrow": "Training",
        "summary": "Your JEFIT routine and recently saved training.",
        "panels": [
            {"title": "Week Plan", "body": "No week plan loaded."},
            {"title": "Decision Trace", "body": "No decision trace loaded."},
        ],
    },
    "trends": {
        "title": "Trend Snapshots",
        "eyebrow": "Metrics",
        "summary": "Weight, sleep, HRV, and training volume.",
        "panels": [
            {"title": "Readiness", "body": "No readiness snapshot loaded."},
            {"title": "Load", "body": "No training load snapshot loaded."},
        ],
    },
    "nutrition": {
        "title": "Nutrition Summary",
        "eyebrow": "Fuel",
        "summary": "Daily macro totals and recent logs.",
        "panels": [
            {"title": "Today", "body": "No daily macro totals loaded."},
            {"title": "Recent Logs", "body": "No recent nutrition logs loaded."},
        ],
    },
    "logs": {
        "title": "Logs",
        "eyebrow": "Observability",
        "summary": "Recent application logs with request and job correlation.",
        "panels": [
            {"title": "Recent Lines", "body": "No log lines loaded."},
        ],
    },
    "jobs": {
        "title": "Jobs",
        "eyebrow": "Operations",
        "summary": "Durable command execution status.",
        "panels": [
            {"title": "Recent Jobs", "body": "No jobs have been recorded."},
        ],
    },
    "alerts": {
        "title": "Alerts",
        "eyebrow": "Operations",
        "summary": "Active and recent operational alerts.",
        "panels": [
            {"title": "Active Alerts", "body": "No active alerts observed."},
            {"title": "Recent Alerts", "body": "No alert history observed."},
        ],
    },
    "scheduler": {
        "title": "Scheduler Status",
        "eyebrow": "Operations",
        "summary": "Expected cron schedule and repair references.",
        "panels": [
            {"title": "Cron", "body": "No schedule loaded."},
        ],
    },
    "history": {
        "title": "Command History",
        "eyebrow": "Audit",
        "summary": "Searchable durable audit records for console command operations.",
        "panels": [
            {"title": "Recent Commands", "body": "No command history has been recorded."},
        ],
    },
    "maintenance": {
        "title": "Maintenance",
        "eyebrow": "Owner tools",
        "summary": "Run a read-only check. You can leave this page and reopen the report in Jobs.",
    },
    "operations": {
        "title": "Operations",
        "eyebrow": "Commands",
        "summary": "Confirmed workflow commands.",
        "panels": [
            {"title": "Sync", "body": "No sync command selected."},
        ],
    },
    "admin": {
        "title": "Admin",
        "eyebrow": "Owner",
        "summary": "Owner-managed users and browser roles.",
        "panels": [
            {"title": "Users", "body": "No users loaded."},
            {"title": "Security", "body": "No security event selected."},
        ],
    },
    "security": {
        "title": "Security",
        "eyebrow": "MFA",
        "summary": "Browser MFA enrollment for owner/operator users.",
        "panels": [
            {"title": "MFA", "body": "No MFA state loaded."},
        ],
    },
}


def _request_path(request: Request) -> str:
    scope = getattr(request, "scope", None)
    if isinstance(scope, dict) and scope.get("path"):
        return str(scope["path"])
    url = getattr(request, "url", None)
    path = getattr(url, "path", None)
    return str(path or "/console")


def _login_redirect(request: Request):
    next_path = quote(_request_path(request), safe="/")
    return RedirectResponse(f"/login?next={next_path}", status_code=303)


def _role_visible(user: AuthUser, min_role: RoleName) -> bool:
    if min_role == ROLE_READ_ONLY:
        return True
    if min_role == ROLE_OPERATOR:
        return user.can_operate
    if min_role == ROLE_OWNER:
        return user.is_owner
    return user.has_role(min_role)


def visible_account_tools(user: AuthUser) -> list[NavItem]:
    return [item for item in ACCOUNT_TOOLS if _role_visible(user, item.min_role)]


def _display_name(user: AuthUser) -> str:
    return user.display_name or user.username


def _render(template_name: str, **context):
    template = _templates.get_template(template_name)
    return HTMLResponse(template.render(**context))


def _console_read_model() -> WebConsoleReadModel:
    return WebConsoleReadModel(
        metrics_service=dependencies.get_metrics_service(),
        nutrition_service=dependencies.get_nutrition_service(),
        plan_service=dependencies.get_plan_service(),
        status_service=dependencies.get_status_service(),
        profile_service=dependencies.get_profile_service(),
    )


BREAK_GLASS_LINKS = (
    {
        "label": "OAuth recovery",
        "href": "/docs/runtime_deploy_runbook.md#withings-oauth-and-token-recovery",
        "summary": "Provider reauthorization and token refresh steps.",
    },
    {
        "label": "Backup and restore",
        "href": "/docs/runtime_deploy_runbook.md#52-backup-and-restore",
        "summary": "Database backup and restore procedure.",
    },
    {
        "label": "Migrations",
        "href": "/docs/runtime_deploy_runbook.md#14-db-migration-path",
        "summary": "Manual schema and migration application flow.",
    },
    {
        "label": "Cron repair",
        "href": "/docs/runtime_deploy_runbook.md#33-cron-renderinstall",
        "summary": "Regenerate and activate the expected crontab.",
    },
    {
        "label": "Service restart",
        "href": "/docs/runtime_deploy_runbook.md#34-heartbeat-service-check-ad-hoc",
        "summary": "Systemd service health and restart checks.",
    },
)


def _operator_reference_links(user: AuthUser) -> tuple[dict[str, str], ...]:
    return BREAK_GLASS_LINKS if user.can_operate else ()


def _command_cards() -> list[dict[str, object]]:
    return [
        {
            "key": "sync",
            "title": "Run Sync",
            "body": "Refresh Withings, Apple Health and activated JEFIT. JEFIT uses its own completed-day window and runs once per job.",
            "endpoint": "/console/operations/run-sync",
            "confirmation": COMMAND_CONFIRMATIONS["sync"],
            "fields": [
                {"name": "days", "label": "Days", "type": "number", "value": 3, "min": 1, "max": 30},
                {"name": "retries", "label": "Retries", "type": "number", "value": 1, "min": 0, "max": 5},
            ],
        },
        {
            "key": "jefit_sync",
            "title": "Sync JEFIT Now",
            "body": "Refresh sessions through yesterday and the current routine. Read one older interval if due. Activate JEFIT in Maintenance first.",
            "endpoint": "/console/operations/run-jefit-sync",
            "confirmation": COMMAND_CONFIRMATIONS["jefit_sync"],
        },
        {
            "key": "withings_sync",
            "title": "Withings Sync",
            "body": "Refresh only Withings measurements and source summaries.",
            "endpoint": "/console/operations/run-withings-sync",
            "confirmation": COMMAND_CONFIRMATIONS["withings_sync"],
            "fields": [
                {"name": "days", "label": "Days", "type": "number", "value": 7, "min": 1, "max": 30},
                {"name": "retries", "label": "Retries", "type": "number", "value": 1, "min": 0, "max": 5},
            ],
        },
        {
            "key": "apple_ingest",
            "title": "Apple Ingest",
            "body": "Ingest only Apple Health exports from Dropbox.",
            "endpoint": "/console/operations/ingest-apple",
            "confirmation": COMMAND_CONFIRMATIONS["apple_ingest"],
        },
        {
            "key": "message_preview",
            "title": "Preview Message",
            "body": "Generate a Telegram message preview without sending it.",
            "endpoint": "/console/operations/preview-message",
            "button_class": "primary-button",
            "message_types": [
                {"value": "plan", "label": "Weekly plan"},
                {"value": "summary", "label": "Daily summary"},
                {"value": "trainer", "label": "Trainer check-in"},
            ],
        },
        {
            "key": "message_resend",
            "title": "Resend Message",
            "body": "Send a selected Telegram message again.",
            "endpoint": "/console/operations/resend-message",
            "confirmation": COMMAND_CONFIRMATIONS["message_resend"],
            "message_types": [
                {"value": "plan", "label": "Weekly plan"},
                {"value": "summary", "label": "Daily summary"},
                {"value": "trainer", "label": "Trainer check-in"},
            ],
        },
        {
            "key": "morning_report_preview",
            "title": "Preview Morning Report",
            "body": "Generate the current morning report without sending it.",
            "endpoint": "/console/operations/morning-report-preview",
            "button_class": "primary-button",
            "fields": [
                {
                    "name": "target_date",
                    "label": "Date override",
                    "type": "date",
                    "value": "",
                },
            ],
        },
        {
            "key": "morning_report_send",
            "title": "Send Morning Report",
            "body": "Generate and send the morning report via Telegram.",
            "endpoint": "/console/operations/morning-report-send",
            "confirmation": COMMAND_CONFIRMATIONS["morning_report_send"],
            "fields": [
                {
                    "name": "target_date",
                    "label": "Date override",
                    "type": "date",
                    "value": "",
                },
            ],
        },

        {
            "key": "deploy",
            "title": "Run Deploy Script",
            "body": "Owner-only manual deploy trigger for webhook fallback.",
            "endpoint": "/console/operations/run-deploy",
            "confirmation": COMMAND_CONFIRMATIONS["deploy"],
            "requires_owner": True,
        },
    ]


def _payload_value(payload: dict[str, Any] | None, key: str, default: Any = None) -> Any:
    if not isinstance(payload, dict):
        return default
    value = payload.get(key)
    return default if value is None else value


def _payload_int(payload: dict[str, Any] | None, key: str, default: int, *, min_value: int, max_value: int) -> int:
    try:
        value = int(_payload_value(payload, key, default))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"{key} must be an integer") from exc
    if value < min_value or value > max_value:
        raise HTTPException(status_code=400, detail=f"{key} must be between {min_value} and {max_value}")
    return value


def _clean_form_payload(payload: dict[str, Any] | None) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for key, value in (payload or {}).items():
        if value == "":
            continue
        cleaned[str(key)] = value
    return cleaned


def _selected_roles(payload: dict[str, Any] | None) -> tuple[str, ...]:
    raw = _payload_value(payload, "roles", ())
    if isinstance(raw, str):
        roles = tuple(part.strip() for part in raw.split(",") if part.strip())
    elif isinstance(raw, (list, tuple, set)):
        roles = tuple(str(part).strip() for part in raw if str(part).strip())
    else:
        roles = ()
    return roles or (ROLE_READ_ONLY,)


def _payload_optional_date(payload: dict[str, Any] | None, key: str) -> date | None:
    raw_value = str(_payload_value(payload, key, "") or "").strip()
    if not raw_value:
        return None
    return _parse_payload_date(raw_value, key)


def _payload_required_date(
    payload: dict[str, Any] | None,
    key: str,
    *,
    job_id: str | None = None,
    request_id: str | None = None,
) -> date:
    raw_value = str(_payload_value(payload, key, "") or "").strip()
    if raw_value:
        return _parse_payload_date(raw_value, key, job_id=job_id, request_id=request_id)
    detail: dict[str, Any] = {
        "code": "invalid_date",
        "message": f"{key} must use YYYY-MM-DD",
        "field": key,
    }
    if job_id:
        detail["job_id"] = job_id
    if request_id:
        detail["request_id"] = request_id
    raise HTTPException(status_code=400, detail=detail)


def _parse_payload_date(
    raw_value: str,
    key: str,
    *,
    job_id: str | None = None,
    request_id: str | None = None,
) -> date:
    try:
        return date.fromisoformat(raw_value)
    except ValueError as exc:
        detail: dict[str, Any] = {
            "code": "invalid_date",
            "message": f"{key} must use YYYY-MM-DD",
            "field": key,
        }
        if job_id:
            detail["job_id"] = job_id
        if request_id:
            detail["request_id"] = request_id
        raise HTTPException(
            status_code=400,
            detail=detail,
        ) from exc


def _query_value(request: Request, key: str, default: str = "") -> str:
    query_params = getattr(request, "query_params", {}) or {}
    getter = getattr(query_params, "get", None)
    value = getter(key, default) if callable(getter) else default
    return str(default if value is None else value)


def _query_int(request: Request, key: str, default: int, *, min_value: int, max_value: int) -> int:
    try:
        value = int(_query_value(request, key, str(default)).strip() or default)
    except (TypeError, ValueError):
        value = default
    return max(min_value, min(value, max_value))


def _require_operator_command_user(request: Request, command: str) -> AuthUser:
    try:
        user = _require_console_role(
            request, ROLE_OPERATOR, require_csrf=True, personal=command in {"food", "talk", "measurements"},
        )
        from pete_e.application.profile_commands import PROFILE_OPERATIONS
        # Retired profile routes still check the original assignment before denial.
        if not retired(command) and command not in PROFILE_OPERATIONS | {
            "nutrition_log_create", "nutrition_log_update", "food", "talk", "measurements", "mfa_start", "mfa_confirm"
        }:
            dependencies.require_global_command(AuthenticatedPrincipal.for_user(user))
        return user
    except (HTTPException, ApplicationError) as exc:
        dependencies.audit_command_event(
            request,
            command=command,
            outcome="authorization_denied",
            summary={"status_code": exc.status_code if isinstance(exc, HTTPException) else exc.http_status},
            level="WARNING",
        )
        raise


def _require_command_confirmation(request: Request, command: str, payload: dict[str, Any] | None) -> None:
    expected = COMMAND_CONFIRMATIONS[command]
    actual = str(_payload_value(payload, "confirmation", "")).strip()
    if actual == expected:
        return

    dependencies.audit_command_event(
        request,
        command=command,
        outcome="confirmation_failed",
        summary={"expected": expected, "provided": bool(actual)},
        level="WARNING",
    )
    raise HTTPException(
        status_code=400,
        detail={
            "code": "confirmation_required",
            "message": f"Type {expected} to confirm this command.",
            "expected_confirmation": expected,
        },
    )


def _require_start_date_confirmation(
    request: Request,
    command: str,
    payload: dict[str, Any] | None,
    start_date: date,
    *,
    job_id: str | None = None,
    request_id: str | None = None,
) -> None:
    expected = start_date.isoformat()
    actual = str(_payload_value(payload, "start_date_confirmation", "")).strip()
    if actual == expected:
        return

    dependencies.audit_command_event(
        request,
        command=command,
        outcome="confirmation_failed",
        summary={"field": "start_date_confirmation", "expected_start_date": expected, "provided": bool(actual)},
        level="WARNING",
    )
    detail: dict[str, Any] = {
        "code": "start_date_confirmation_required",
        "message": f"Type {expected} in Confirm start date before starting this command.",
        "expected_start_date": expected,
        "field": "start_date_confirmation",
    }
    if job_id:
        detail["job_id"] = job_id
    if request_id:
        detail["request_id"] = request_id
    raise HTTPException(status_code=400, detail=detail)


def _audit_command_start(request: Request, command: str, summary: dict[str, Any]) -> None:
    dependencies.audit_command_event(request, command=command, outcome="started", summary=summary)


def _audit_command_success(request: Request, command: str, summary: dict[str, Any]) -> None:
    dependencies.audit_command_event(request, command=command, outcome="succeeded", summary=summary)


def _audit_command_failure(request: Request, command: str, exc: Exception) -> None:
    status_code = getattr(exc, "http_status", getattr(exc, "status_code", 500))
    dependencies.audit_command_event(
        request,
        command=command,
        outcome="failed",
        summary={"status_code": status_code, "error": str(getattr(exc, "detail", exc))},
        level="ERROR",
    )


def _morning_report_result_summary(result: MorningReportResult) -> str:
    return result.summary_line()


def _generate_console_message_preview(message_type: MessageType) -> MessagePreviewResult:
    return dependencies.get_message_preview_service().preview(message_type)


def _console_message_preview_summary(result: MessagePreviewResult) -> str:
    return result.summary_line()


def _morning_report_failure(
    *,
    exc: Exception,
    job_id: str,
    request_id: str,
    default_code: str,
    default_message: str,
) -> HTTPException:
    if isinstance(exc, ApplicationError) and exc.http_status < 500:
        return HTTPException(status_code=exc.http_status, detail={"code": exc.code, "message": str(exc), "job_id": job_id, "request_id": request_id})
    if isinstance(exc, HTTPException):
        status_code = exc.status_code
        detail = exc.detail
        if isinstance(detail, dict):
            enriched = {**detail, "job_id": job_id, "request_id": request_id}
        else:
            enriched = {
                "code": default_code,
                "message": str(detail or default_message),
                "job_id": job_id,
                "request_id": request_id,
            }
        return HTTPException(status_code=status_code, detail=enriched)

    message = str(exc).strip() or default_message
    return HTTPException(
        status_code=500,
        detail={
            "code": default_code,
            "message": message,
            "job_id": job_id,
            "request_id": request_id,
        },
    )


def _apple_ingest_source_statuses(result: AppleHealthIngestResult) -> dict[str, str]:
    statuses = dict(result.statuses or {})
    if statuses:
        return {str(source): str(status) for source, status in statuses.items()}
    return {"Apple Health": "ok" if result.success else "failed"}


def _apple_ingest_failed_sources(result: AppleHealthIngestResult) -> list[str]:
    failures = [str(source) for source in result.failures or ()]
    if failures or result.success:
        return failures
    return ["Apple Health"]


def _apple_ingest_summary(result: AppleHealthIngestResult) -> str:
    statuses = _apple_ingest_source_statuses(result)
    status_fragment = ", ".join(f"{source}={status}" for source, status in statuses.items())
    verdict = (
        "success"
        if result.success
        else "partial"
        if "partial" in statuses.values()
        else "failed"
    )
    import_summary = result.summary
    if import_summary is None:
        return f"Apple ingest summary: result={verdict} | {status_fragment}"
    return (
        f"Apple ingest summary: result={verdict} | {status_fragment} | "
        f"files={len(import_summary.sources)} | workouts={import_summary.workouts} | "
        f"metric_points={import_summary.daily_points} | hr_days={import_summary.hr_days} | "
        f"sleep_days={import_summary.sleep_days} | failures={len(result.failure_details)}"
    )


def _apple_ingest_import_summary(result: AppleHealthIngestResult) -> dict[str, Any] | None:
    import_summary = result.summary
    if import_summary is None:
        return None
    return {
        "sources": list(import_summary.sources),
        "source_file_count": len(import_summary.sources),
        "workouts": import_summary.workouts,
        "daily_points": import_summary.daily_points,
        "hr_days": import_summary.hr_days,
        "sleep_days": import_summary.sleep_days,
    }


def _apple_ingest_failure_details(result: AppleHealthIngestResult) -> list[dict[str, Any]]:
    return [
        {
            "stage": failure.stage,
            "reason": failure.reason,
            "file_path": failure.file_path,
            "modified_at": failure.modified_at.isoformat() if failure.modified_at else None,
        }
        for failure in result.failure_details
    ]


def _console_view(request: Request, user: AuthUser) -> str:
    # Preserve existing read-only sessions. A view preference never grants a role.
    if user.is_owner:
        choice = request.cookies.get("pete_standard_view")
        if choice == str(user.id):
            return "preview"
        if choice == f"personal-{user.id}":
            return "personal"
    return "normal"


def _require_console_role(
    request: Request, role: RoleName, *, require_csrf: bool = False, personal: bool = False,
) -> AuthUser:
    user = require_role(request, role, require_csrf=require_csrf)
    view = _console_view(request, user)
    if view == "preview" or (view == "personal" and not personal):
        raise HTTPException(status_code=403, detail="Switch back to owner view to use this tool")
    return user


def _render_console(
    request: Request,
    page_key: str,
    *,
    min_role: RoleName = ROLE_READ_ONLY,
    template_name: str = "console/page.html",
    context_loader: Callable[[AuthUser], dict[str, object]] | None = None,
    **context,
):
    try:
        user = require_browser_user(request)
    except HTTPException as exc:
        if exc.status_code == 401:
            return _login_redirect(request)
        raise

    owner_id = user.id if user.is_owner else None
    view = _console_view(request, user)
    if view == "personal" and not any(item.key == page_key for item in PRIMARY_NAV):
        return RedirectResponse("/console", status_code=303)
    if view == "preview":
        if min_role != ROLE_READ_ONLY:
            return RedirectResponse("/console", status_code=303)
        user = replace(user, roles=(ROLE_READ_ONLY,))

    if not _role_visible(user, min_role):
        raise HTTPException(status_code=403, detail="Insufficient role")

    if page_key in {"status", "alerts", "scheduler", "logs", "history"}:
        dependencies.require_global_read(AuthenticatedPrincipal.for_user(user))

    if context_loader is not None:
        context.update(context_loader(user))

    page = PAGE_CONTENT[page_key]
    network_scope = None
    if user.is_owner and view == "normal":
        # Partition optional tab-local measurements across sign-ins.
        token = dependencies.session_token_from_request(request)
        if token:
            network_scope = sha256(f"network:{user.id}:{token}".encode()).hexdigest()[:24]
            request.state.console_timing = True
    return _render(
        template_name,
        network_scope=network_scope,
        active_nav="account" if page_key == "usage" or any(item.key == page_key for item in ACCOUNT_TOOLS) else page_key,
        owner_id=owner_id,
        standard_view=view == "preview",
        personal_view=view == "personal",
        nav_items=tuple(item for item in PRIMARY_NAV if _role_visible(user, item.min_role)),
        page=page,
        request_path=_request_path(request),
        user=user,
        user_display_name=_display_name(user),
        break_glass_links=_operator_reference_links(user) if view == "normal" else (),
        **context,
    )


@router.get("/login")
def login_page(request: Request):
    if current_user_from_session(request) is not None:
        return RedirectResponse("/console", status_code=303)
    query_params = getattr(request, "query_params", {}) or {}
    next_path = _safe_next_path(query_params.get("next", "/console"))
    if any(key in query_params for key in _LOGIN_CREDENTIAL_QUERY_KEYS):
        return RedirectResponse(f"/login?next={quote(next_path, safe='/')}", status_code=303)
    return _render("auth/login.html", next_path=next_path)


@router.get("/console")
def console_index(request: Request, background_tasks: fastapi.BackgroundTasks = None):
    def launch(user: AuthUser) -> dict[str, object]:
        if background_tasks is not None:
            background_tasks.add_task(dependencies.warm_trends, user)
        return {}

    def today_context(user: AuthUser) -> dict[str, object]:
        model = _console_read_model()
        principal = AuthenticatedPrincipal.for_user(user)
        today = _operator_today()
        plan = model.plan(target_date=today, principal=principal)
        today = plan.get("today", today)
        monday = today - timedelta(days=today.weekday())
        try:
            nutrition = model.nutrition(target_date=today, principal=principal, include_logs=False)
        except ApplicationError:
            nutrition = {"error": "Nutrition unavailable"}
        return {
            "today": today,
            "week": [monday + timedelta(days=i) for i in range(7)],
            "pete_poses": [CONSOLE_ASSETS[pose] for pose in PETE_POSES],
            "plan_view": plan,
            "nutrition_view": nutrition,
            "trends_view": model.snapshots(target_date=today, principal=principal),
        }

    # An authenticated launch must not wait for optional training and health reads.
    full = request.query_params.get("view") == "full"
    response = _render_console(
        request, "dashboard", context_loader=today_context if full else launch,
        loading_today=not full,
    )
    response.headers["Cache-Control"] = "private, no-store"
    return response


@router.get("/console/account")
def console_account(request: Request):
    return _render_console(
        request,
        "account",
        template_name="console/account.html",
        context_loader=lambda user: {
            "account_tools": [] if _console_view(request, user) == "personal" else visible_account_tools(user),
            "connections": _console_read_model().connections(AuthenticatedPrincipal.for_user(user)),
        },
    )


@router.get("/console/ai-usage", include_in_schema=False)
def console_ai_usage(request: Request):
    from pete_e.application import composition
    from pete_e.infrastructure.ai_usage import UsageLedger

    if "authorization" in request.headers or "x-api-key" in request.headers or request.query_params:
        raise HTTPException(403, "Browser session required.")

    def context(user):
        return {"usage": usage_report.usage_view(
            user, dependencies.get_profile_service(), UsageLedger(dependencies.get_dal().pool),
            composition.provide_ai_service(),
        )}

    response = _render_console(request, "usage", min_role=ROLE_OPERATOR,
                               template_name="console/usage.html", context_loader=context)
    response.headers["Cache-Control"] = "private, no-store"
    return response


def _telegram_browser_only(request: Request) -> None:
    if "authorization" in request.headers or "x-api-key" in request.headers or request.query_params:
        raise HTTPException(403, "Owner browser session required")


@router.get("/console/telegram-delivery", include_in_schema=False)
def console_telegram_delivery(request: Request):
    _telegram_browser_only(request)

    def context(user: AuthUser):
        dependencies.enforce_command_rate_limit(request, "telegram_delivery")
        return {"profiles": telegram_setup.overview(
            AuthenticatedPrincipal.for_user(user), dependencies.get_dal().pool
        )}

    response = _render_console(
        request, "telegram", min_role=ROLE_OWNER,
        template_name="console/telegram_delivery.html", context_loader=context,
    )
    response.headers["Cache-Control"] = "private, no-store"
    return response


@router.post("/console/telegram-delivery/{action}", include_in_schema=False)
def console_telegram_setup(request: Request, action: str, payload: dict[str, Any]):
    _telegram_browser_only(request)
    if action not in {"code", "link"}:
        raise HTTPException(404, "Unknown setup action")
    command = f"telegram_{action}"
    owner = _require_owner_command_user(request, command)
    dependencies.enforce_command_rate_limit(
        request, command, max_requests=3 if action == "code" else 5, window_seconds=600,
    )
    expected = {"profile_id"} if action == "code" else {"profile_id", "code", "confirmation"}
    if set(payload) != expected or not re.fullmatch(r"[1-9][0-9]{0,18}", str(payload.get("profile_id"))):
        raise HTTPException(400, "Choose a profile in Telegram delivery")
    code = None
    if action == "link":
        _require_command_confirmation(request, command, payload)
        if not isinstance(payload["code"], str):
            raise HTTPException(400, "Enter the Telegram code")
        code = payload["code"].strip()
    profile_id = int(payload["profile_id"])
    audit = {"profile_id": profile_id}
    _audit_command_start(request, command, audit)
    try:
        summary = telegram_setup.verify(
            AuthenticatedPrincipal.for_user(owner), dependencies.get_dal().pool,
            dependencies.session_token_from_request(request), profile_id, code=code,
        )
    except ApplicationError as exc:
        _audit_command_failure(request, command, exc)
        raise HTTPException(exc.http_status, {"code": exc.code, "message": exc.message}) from exc
    except Exception:
        # Database exceptions can contain recipient identifiers.
        dependencies.audit_command_event(request, command=command, outcome="failed", summary=audit, level="ERROR")
        raise HTTPException(503, "Setup unavailable. Check Telegram delivery before retrying.") from None
    _audit_command_success(request, command, audit)
    return JSONResponse({"success": True, "summary": summary}, headers={"Cache-Control": "no-store"})


@router.get("/console/release", include_in_schema=False)
def console_release(request: Request):
    if "authorization" in request.headers or "x-api-key" in request.headers or request.query_params:
        raise HTTPException(403, "Owner browser session required")

    def context(user: AuthUser):
        dependencies.enforce_command_rate_limit(request, "release_checks")
        return {"release": release_diagnostics.overview(
            AuthenticatedPrincipal.for_user(user), lambda: dependencies.get_dal().pool
        )}

    response = _render_console(
        request, "release", min_role=ROLE_OWNER,
        template_name="console/release.html", context_loader=context,
    )
    response.headers["Cache-Control"] = "private, no-store"
    return response


@router.get("/console/status")
def console_status(request: Request):
    def status_context(user: AuthUser) -> dict[str, object]:
        dependencies.enforce_command_rate_limit(request, "deep_status")
        return {
            "status_view": _console_read_model().status(
                target_date=_operator_today(),
                timeout=DEFAULT_TIMEOUT_SECONDS,
                principal=AuthenticatedPrincipal.for_user(user),
            )
        }

    return _render_console(
        request,
        "status",
        min_role=ROLE_OPERATOR,
        template_name="console/status.html",
        context_loader=status_context,
    )


@router.get("/console/plan")
def console_plan(request: Request):
    week_view = _query_value(request, "week", "current").strip().lower()
    if week_view not in {"current", "next"}:
        week_view = "current"
    return _render_console(
        request,
        "plan",
        template_name="console/plan.html",
        context_loader=lambda user: {
            "plan_view": _console_read_model().plan(
                target_date=_operator_today(),
                week_view=week_view,
                principal=AuthenticatedPrincipal.for_user(user),
            )
        },
    )


@router.get("/console/trends")
def console_trends(request: Request):
    view = _query_value(request, "view", "shell")

    def context(user: AuthUser):
        if view not in {"shell", "chart", "summary", "full"}:
            raise HTTPException(400, "Unknown Trends view.")
        window = _query_value(request, "days", str(DEFAULT_CHART_DAYS))
        if window not in {str(days) for days in CHART_WINDOWS}:
            raise HTTPException(400, "Unsupported chart range.")
        today = _operator_today()
        # Reject a late fragment in a different login, role or calendar day.
        token = dependencies.session_token_from_request(request)
        scope = sha256(f"trends:{token}:{user.id}:{user.roles}:{today}".encode()).hexdigest()[:24]
        result = {
            "trend_scope": scope, "trend_view": view, "trend_days": int(window),
            "trend_today": today, "trend_first": today - timedelta(days=HISTORY_DAYS - 1),
        }
        if view == "shell":
            return result
        with dependencies.trace_trends(view) as timings:
            model = _console_read_model()
            principal = AuthenticatedPrincipal.for_user(user)
            if view == "chart":
                data = model.trend_chart(target_date=today, principal=principal, days=int(window))
            elif view == "summary":
                data = model.snapshots(target_date=today, principal=principal)
            else:
                data = model.trends(target_date=today, principal=principal)
        return {**result, "trends_view": data, "trend_timings": timings.report()}

    template = "trend_part" if view in {"chart", "summary"} else "trends"
    return _render_console(
        request, "trends", template_name=f"console/{template}.html", context_loader=context,
    )


def _measurements(user: AuthUser):
    from pete_e.application.body_measurements import Measurements
    from pete_e.infrastructure.measurement_repository import MeasurementRepository

    profile = dependencies.get_profile_service().resolve_profile(
        None, principal=AuthenticatedPrincipal.for_user(user),
    )
    return Measurements(MeasurementRepository(dependencies.get_dal().pool), profile, user.id)


@router.get("/console/measurements", include_in_schema=False)
def console_measurements(request: Request, day: date | None = None):
    if "authorization" in request.headers or "x-api-key" in request.headers or set(request.query_params) - {"day"}:
        raise HTTPException(403, "Browser session required.")
    response = _render_console(
        request, "trends", min_role=ROLE_OPERATOR,
        template_name="console/measurements.html",
        context_loader=lambda user: {"measurements": _measurements(user).view(day)},
    )
    response.headers["Cache-Control"] = "private, no-store"
    return response


def _save_measurements(request: Request, body: bytes):
    from pydantic import ValidationError
    from pete_e.application.body_measurements import Reading

    try:
        reading = Reading.model_validate_json(body)
    except ValidationError:
        raise HTTPException(400, "Check the date, age and measurements. Use at most one decimal place.") from None
    user = _require_console_role(request, ROLE_OPERATOR, require_csrf=True, personal=True)
    try:
        revision = _measurements(user).save(reading)
    except ApplicationError as exc:
        dependencies.audit_command_event(request, command="measurements", outcome="failed", level="WARNING",
                                         summary={"status_code": exc.http_status})
        raise
    except Exception:
        raise HTTPException(503, "Unable to verify the save. Reload to check your measurements.") from None
    _audit_command_success(request, "measurements", {"user_id": user.id})
    return JSONResponse({"day": reading.day.isoformat(), "revision": revision},
                        headers={"Cache-Control": "private, no-store"})


@router.post("/console/measurements", include_in_schema=False)
async def measurements_command(request: Request):
    from starlette.concurrency import run_in_threadpool

    if "authorization" in request.headers or "x-api-key" in request.headers or request.query_params:
        raise HTTPException(403, "Browser session required.")
    await run_in_threadpool(_require_operator_command_user, request, "measurements")
    await run_in_threadpool(dependencies.enforce_command_rate_limit, request, "measurements")
    body = await _browser_json(request, image=False)
    return await run_in_threadpool(_save_measurements, request, body)


def _food_service(user: AuthUser):
    from pete_e.application.food import FoodService
    from pete_e.infrastructure.food_repository import FoodRepository

    profile = dependencies.get_profile_service().resolve_profile(
        None, principal=AuthenticatedPrincipal.for_user(user),
    )
    return FoodService(FoodRepository(dependencies.get_dal().pool), profile, user.id)


@router.get("/console/food", include_in_schema=False)
def console_food(request: Request, day: date | None = None):
    if "authorization" in request.headers or "x-api-key" in request.headers:
        raise HTTPException(403, "Browser session required.")

    def context(user: AuthUser):
        from pete_e.application.composition import provide_ai_service
        from pete_e.application.food import brew

        service = _food_service(user)
        view = service.day(day)
        view["brew"] = brew().model_dump()
        view["estimation"] = provide_ai_service().allows_food(service.profile_id)
        selected = date.fromisoformat(view["date"])
        if selected > date.fromisoformat(view["today"]) or selected == date.min:
            raise HTTPException(400, "Select today or an earlier date.")
        return {
            "food": view, "selected": selected,
            "previous": selected - timedelta(days=1), "following": selected + timedelta(days=1),
        }

    response = _render_console(
        request, "nutrition", min_role=ROLE_OPERATOR, template_name="console/food.html",
        context_loader=context,
    )
    response.headers["Cache-Control"] = "private, no-store"
    return response


@router.get("/console/food/products", include_in_schema=False)
def food_products(request: Request):
    if "authorization" in request.headers or "x-api-key" in request.headers or request.query_params:
        raise HTTPException(403, "Browser session required.")
    user = _require_console_role(request, ROLE_OPERATOR, personal=True)
    return JSONResponse(_food_service(user).catalogue(), headers={"Cache-Control": "private, no-store"})


def _food_authorize(request: Request, preview: bool):
    if "authorization" in request.headers or "x-api-key" in request.headers or request.query_params:
        raise HTTPException(403, "Browser session required.")
    user = _require_operator_command_user(request, "food")
    if preview:
        dependencies.enforce_command_rate_limit(request, "food_preview", max_requests=90)
    else:
        dependencies.enforce_command_rate_limit(request, "food")
    return user


def _food_submit(request: Request, user: AuthUser, body: bytes, estimation: bool, preview: bool):
    from pydantic import ValidationError
    from pete_e.application.food import COMMAND, Preview
    from pete_e.application.food_estimates import ESTIMATE_COMMAND, Analyse, UploadCheck, analyse
    from pete_e.application.composition import provide_ai_service

    try:
        if preview:
            result = _food_service(user).preview(Preview.model_validate_json(body))
            return JSONResponse(result, headers={"Cache-Control": "private, no-store"})
        command = ESTIMATE_COMMAND.validate_json(body) if estimation else COMMAND.validate_json(body)
    except ValidationError as exc:
        if estimation:
            dependencies.audit_command_event(
                request, command="food", outcome="failed", level="WARNING",
                summary={"action": "invalid_estimate_request", "status_code": 400},
            )
            raise HTTPException(400, "Invalid estimate request. Reload Food and check your diary.") from None
        error = exc.errors(include_input=False, include_url=False)[0]
        message = "Check the meal name, quantities, units and nutrition values."
        if "label" in error["loc"]:
            message = "Check the product, barcode, label values and source."
            if error["type"] == "value_error":
                message = error["msg"].removeprefix("Value error, ")
        raise HTTPException(400, message) from None
    try:
        if isinstance(command, UploadCheck):
            # Use the real upload route and browser protections, without doing inference.
            if command.scope != _food_service(user).scope:
                raise ForbiddenError("Reload Food for your current profile.")
            _audit_command_success(request, "food", {"action": command.action, "bytes": len(body)})
            return JSONResponse(
                {"action": command.action, "event_id": str(command.event_id), "bytes": len(body)},
                headers={"Cache-Control": "private, no-store"},
            )
        if isinstance(command, Analyse):
            def resolve():
                return _food_service(_require_console_role(request, ROLE_OPERATOR, require_csrf=True, personal=True))
            receipt = analyse(command, provide_ai_service(), resolve)
        else:
            receipt = _food_service(user).execute(command)
    except ApplicationError as exc:
        dependencies.audit_command_event(
            request, command="food", outcome="failed", level="WARNING",
            summary={"action": command.action, "status_code": exc.http_status},
        )
        raise
    except Exception:
        raise HTTPException(503, "Receipt unavailable. Check before trying again.") from None
    _audit_command_success(request, "food", {"user_id": user.id, "action": command.action})
    return JSONResponse(fastapi.encoders.jsonable_encoder(receipt), headers={"Cache-Control": "private, no-store"})


@router.post("/console/food", include_in_schema=False)
async def console_food_command(request: Request):
    return await _food_body(request, estimation=False)


@router.post("/console/food/estimate", include_in_schema=False)
async def console_food_estimate(request: Request):
    return await _food_body(request, estimation=True)


@router.post("/console/food/preview", include_in_schema=False)
async def console_food_preview(request: Request):
    return await _food_body(request, estimation=False, preview=True)


async def _food_body(request: Request, *, estimation: bool, preview: bool = False):
    from starlette.concurrency import run_in_threadpool

    user = await run_in_threadpool(_food_authorize, request, preview)
    body = await _browser_json(request, image=estimation)
    return await run_in_threadpool(_food_submit, request, user, body, estimation, preview)


async def _browser_json(request, *, image):
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "JSON required.")
    limit = 65536 + (4 * 1024 * 1024 if image else 0)
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > limit:
            raise HTTPException(413, "Request too large.")
        body.extend(chunk)
    return bytes(body)


def _talk_service(request: Request, user: AuthUser):
    from pete_e.application import composition
    from pete_e.application.talk import TalkService
    from pete_e.infrastructure.talk_repository import TalkRepository

    food = _food_service(user)
    dal = dependencies.get_dal()
    principal = AuthenticatedPrincipal.for_user(user)

    def report(kind):
        metrics = composition.provide_metrics_service(dal=dal, profile_service=dependencies.get_profile_service())
        return metrics.browser_coach_report(kind, principal=principal, profile_id=food.profile_id)

    def resolve():
        return _food_service(_require_console_role(request, ROLE_OPERATOR, require_csrf=True, personal=True))

    return TalkService(TalkRepository(dal.pool, food.profile_id, user.id), food,
                       composition.provide_ai_service(), report, resolve)


@router.get("/console/talk", include_in_schema=False)
def console_talk(request: Request, thread: UUID | None = None, before: int | None = None, new: bool = False):
    if "authorization" in request.headers or "x-api-key" in request.headers or set(request.query_params) - {"thread", "before", "new"}:
        raise HTTPException(403, "Browser session required.")
    if (new and thread) or (before is not None and (not thread or not 1 < before < 2147483647)):
        raise HTTPException(400, "Choose a conversation.")

    def context(user):
        view = _talk_service(request, user).view(thread, before)
        if new:
            view.update(thread_id=None, version=0, turns=[])
        return {"talk": view, "older": before is not None}

    response = _render_console(request, "talk", min_role=ROLE_OPERATOR,
                               template_name="console/talk.html", context_loader=context)
    response.headers["Cache-Control"] = "private, no-store"
    return response


def _talk_submit(request: Request, body: bytes):
    from pydantic import ValidationError
    from pete_e.application.talk import COMMAND

    try:
        command = COMMAND.validate_json(body)
    except ValidationError:
        raise HTTPException(400, "Check the message and attachment.") from None
    user = _require_console_role(request, ROLE_OPERATOR, require_csrf=True, personal=True)
    try:
        result = _talk_service(request, user).execute(command)
    except ApplicationError as exc:
        dependencies.audit_command_event(request, command="talk", outcome="failed", level="WARNING",
                                         summary={"action": command.action, "status_code": exc.http_status})
        raise
    except Exception:
        raise HTTPException(503, "Chat is unavailable. Check your history before trying again.") from None
    _audit_command_success(request, "talk", {"user_id":user.id, "action":command.action})
    return JSONResponse(fastapi.encoders.jsonable_encoder(result), headers={"Cache-Control":"private, no-store"})


@router.post("/console/talk", include_in_schema=False)
async def talk_command(request: Request):
    from starlette.concurrency import run_in_threadpool

    if "authorization" in request.headers or "x-api-key" in request.headers or request.query_params:
        raise HTTPException(403, "Browser session required.")
    await run_in_threadpool(_require_operator_command_user, request, "talk")
    await run_in_threadpool(dependencies.enforce_command_rate_limit, request, "talk")
    body = await _browser_json(request, image=True)
    return await run_in_threadpool(_talk_submit, request, body)


@router.get("/console/nutrition")
def console_nutrition(request: Request):
    return _render_console(
        request,
        "nutrition",
        template_name="console/nutrition.html",
        context_loader=lambda user: {
            "nutrition_view": _console_read_model().nutrition(
                target_date=_operator_today(),
                principal=AuthenticatedPrincipal.for_user(user),
            )
        },
    )


@router.post("/console/nutrition/logs")
def console_create_nutrition_log(request: Request, payload: dict[str, Any] | None = None):
    command = "nutrition_log_create"
    user = _require_operator_command_user(request, command)
    cleaned = _clean_form_payload(payload)
    try:
        dependencies.enforce_command_rate_limit(request, command)
        resolved = dependencies.get_profile_service().resolve_profile(
            None,
            principal=AuthenticatedPrincipal.for_user(user),
        )
        log = dependencies.get_nutrition_service().log_macros_for_profile(
            resolved.id,
            cleaned,
            timezone_name=resolved.timezone,
        )
        local_date = str(log.get("local_date") or _operator_today().isoformat())[:10]
        summary = dependencies.get_nutrition_service().daily_summary_for_profile(
            resolved.id,
            local_date,
        )
    except ApplicationError as exc:
        _audit_command_failure(request, command, exc)
        raise HTTPException(status_code=exc.http_status, detail={"code": exc.code, "message": exc.message}) from exc
    response = {"success": True, "command": command, "summary": "Nutrition log saved.", "log": log, "daily_summary": summary}
    _audit_command_success(request, command, {"log_id": log.get("id"), "local_date": log.get("local_date"), "user_id": user.id})
    return response


@router.post("/console/nutrition/logs/{log_id}")
def console_update_nutrition_log(log_id: int, request: Request, payload: dict[str, Any] | None = None):
    command = "nutrition_log_update"
    user = _require_operator_command_user(request, command)
    cleaned = _clean_form_payload(payload)
    try:
        dependencies.enforce_command_rate_limit(request, command)
        resolved = dependencies.get_profile_service().resolve_profile(
            None,
            principal=AuthenticatedPrincipal.for_user(user),
        )
        log = dependencies.get_nutrition_service().update_log_for_profile(
            resolved.id,
            log_id,
            cleaned,
            timezone_name=resolved.timezone,
        )
        local_date = str(log.get("local_date") or _operator_today().isoformat())[:10]
        summary = dependencies.get_nutrition_service().daily_summary_for_profile(
            resolved.id,
            local_date,
        )
    except ApplicationError as exc:
        _audit_command_failure(request, command, exc)
        raise HTTPException(status_code=exc.http_status, detail={"code": exc.code, "message": exc.message}) from exc
    response = {"success": True, "command": command, "summary": "Nutrition log updated.", "log": log, "daily_summary": summary}
    _audit_command_success(request, command, {"log_id": log.get("id"), "local_date": log.get("local_date"), "user_id": user.id})
    return response


@router.get("/console/alerts")
def console_alerts(request: Request):
    severity = _query_value(request, "severity").strip()
    alert_type = _query_value(request, "type").strip()
    return _render_console(
        request,
        "alerts",
        min_role=ROLE_OPERATOR,
        template_name="console/alerts.html",
        context_loader=lambda _user: {
            "alerts_view": _console_read_model().alerts(
                severity=severity or None,
                alert_type=alert_type or None,
            )
        },
    )


@router.get("/console/scheduler")
def console_scheduler(request: Request):
    return _render_console(
        request,
        "scheduler",
        min_role=ROLE_OPERATOR,
        template_name="console/scheduler.html",
        context_loader=lambda _user: {"scheduler_view": _console_read_model().scheduler()},
    )


@router.get("/console/logs")
def console_logs(request: Request):
    lines = _query_int(request, "lines", 200, min_value=1, max_value=1000)
    tag = _query_value(request, "tag").strip()
    outcome = _query_value(request, "outcome").strip()
    return _render_console(
        request,
        "logs",
        template_name="console/logs.html",
        context_loader=lambda _user: {
            "logs_view": _console_read_model().logs(
                lines=lines,
                tag=tag or None,
                outcome=outcome or None,
            )
        },
    )


@router.get("/console/jobs")
def console_jobs(request: Request):
    limit = _query_int(request, "limit", 25, min_value=1, max_value=100)
    return _render_console(
        request,
        "jobs",
        min_role=ROLE_OPERATOR,
        template_name="console/jobs.html",
        context_loader=lambda _user: {
            "current_jobs": _visible_jobs(_user, current=True),
            "jobs": _visible_jobs(_user, limit=limit),
            "selected_job": None,
        },
    )


@router.get("/console/jobs/{job_id}")
def console_job_detail(request: Request, job_id: str):
    return _render_console(
        request,
        "jobs",
        min_role=ROLE_OPERATOR,
        template_name="console/jobs.html",
        context_loader=lambda _user: {
            "current_jobs": _visible_jobs(_user, current=True),
            "jobs": _visible_jobs(_user),
            "selected_job": _authorized_job(job_id, _user),
        },
    )


@router.get("/console/jobs/{job_id}/status")
def console_job_status(request: Request, job_id: str):
    job = _authorized_job(job_id, _require_console_role(request, ROLE_OPERATOR))
    return JSONResponse({"job": job.to_status_payload()})


def _command_history_context(request: Request) -> dict[str, object]:
    limit = _query_int(request, "limit", 25, min_value=1, max_value=100)
    query = _query_value(request, "q").strip()
    command = _query_value(request, "command").strip()
    outcome = _query_value(request, "outcome").strip()
    entries = dependencies.get_job_service().list_command_history(
        limit=limit,
        query=query or None,
        command=command or None,
        outcome=outcome or None,
    )
    return {
        "history_entries": entries,
        "history_filters": {
            "limit": limit,
            "q": query,
            "command": command,
            "outcome": outcome,
        },
    }


@router.get("/console/history")
def console_command_history(request: Request):
    return _render_console(
        request,
        "history",
        min_role=ROLE_OPERATOR,
        template_name="console/history.html",
        context_loader=lambda _user: _command_history_context(request),
    )


@router.get("/console/history.json")
def console_command_history_api(request: Request):
    dependencies.require_global_read(AuthenticatedPrincipal.for_user(_require_console_role(request, ROLE_OPERATOR)))
    context = _command_history_context(request)
    entries = context["history_entries"]
    return JSONResponse(
        {
            "filters": context["history_filters"],
            "entries": [entry.to_payload() for entry in entries],
        }
    )


@router.get("/console/maintenance")
def console_maintenance(request: Request):
    from pete_e.infrastructure.maintenance import PACKAGES

    def context(_user):
        jobs = dependencies.get_job_service().list_recent_jobs(limit=100)
        return {
            "packages": PACKAGES,
            "reports": [job for job in jobs if job.operation == "maintenance"][:10],
        }

    return _render_console(
        request,
        "maintenance",
        min_role=ROLE_OWNER,
        template_name="console/maintenance.html",
        context_loader=context,
    )


def _network_browser_request(request: Request) -> None:
    if "authorization" in request.headers or "x-api-key" in request.headers or request.query_params:
        raise HTTPException(403, "Browser session required.")


@router.get("/console/maintenance/network", include_in_schema=False)
def console_network(request: Request):
    _network_browser_request(request)
    return _render_console(
        request, "maintenance", min_role=ROLE_OWNER, template_name="console/network.html",
    )


@router.get("/console/maintenance/network/{sample}", include_in_schema=False)
def console_network_sample(request: Request, sample: str):
    _network_browser_request(request)
    _require_console_role(request, ROLE_OWNER, require_csrf=True)
    if sample not in {"ping", "download"}:
        raise HTTPException(404, "Unknown network sample.")
    dependencies.enforce_command_rate_limit(
        request, "network_sample", max_requests=30, window_seconds=60,
    )
    # Fixed, incompressible test bytes. No client-selected size, URL or file.
    request.state.console_timing = True
    return fastapi.Response(
        content=os.urandom(256 * 1024) if sample == "download" else b"pete",
        media_type="application/octet-stream",
        headers={"Cache-Control": "private, no-store, no-transform"},
    )


@router.get("/console/maintenance/backups")
def console_backups(request: Request):
    import time
    from pete_e.infrastructure import backup_retention as retention, backup_report

    def context(user):
        from pete_e.infrastructure.backup_destination import status
        state = retention.read_state()
        pending = state.get("preview")
        if pending and (pending["owner"] != user.id or pending["expires"] < time.time()):
            pending = None
        jobs = dependencies.get_job_service().list_recent_jobs(limit=100)
        return {
            "destination_status": status(), "retention": state, "pending": pending, "limits": retention.LIMITS,
            "confirm": retention.CONFIRM, "storage": backup_report.storage(),
            "upload": backup_report.upload_status(),
            "runs": [j for j in jobs if j.operation == "maintenance"
                     and (j.request_summary or {}).get("package") == "retention"][:5],
        }

    response = _render_console(
        request, "maintenance", min_role=ROLE_OWNER,
        template_name="console/backups.html", context_loader=context,
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post("/console/maintenance/backups/manage")
def console_backup_manage(request: Request, payload: dict[str, Any] | None = None):
    from pete_e.infrastructure import backup_retention as retention

    command = "backup_retention"
    user = _require_owner_command_user(request, command)
    dependencies.require_global_command(AuthenticatedPrincipal.for_user(user))
    dependencies.enforce_command_rate_limit(request, command)
    try:
        action, data = retention.validate(payload or {})
    except retention.Rejected as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    job_id = dependencies.prepare_job_context(request, "maintenance")
    correlation = get_or_create_correlation_id(request)
    summary = {"package": "retention", "title": f"Dropbox backups · {action}"}
    _audit_command_start(request, command, summary)
    try:
        dependencies.get_job_service().enqueue_callback(
            job_id=job_id,
            operation="maintenance",
            requester=user,
            request_id=correlation,
            correlation_id=correlation,
            request_summary=summary,
            auth_scheme=getattr(request.state, "auth_scheme", None),
            callback=lambda: retention.execute(action, user.id, data),
            result_summary_builder=str,
            timeout_seconds=1200,
        )
    except Exception as exc:
        _audit_command_failure(request, command, exc)
        raise
    response = {
        "status": "queued", "command": command, "job_id": job_id,
        "status_url": f"/console/jobs/{job_id}",
        "status_api_url": f"/console/jobs/{job_id}/status",
    }
    _audit_command_success(request, command, {**response, **summary})
    return response


@router.get("/console/maintenance/nutrition")
def console_nutrition_reader(request: Request):
    from pete_e.infrastructure import nutrition_reader

    def context(_user):
        try:
            return nutrition_reader.overview()
        except Exception:
            return {"unavailable": True}

    response = _render_console(
        request, "maintenance", min_role=ROLE_OWNER,
        template_name="console/nutrition_reader.html", context_loader=context,
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post("/console/maintenance/nutrition/manage")
def console_manage_nutrition_reader(request: Request, payload: dict[str, Any] | None = None):
    from uuid import UUID

    from pete_e.infrastructure import nutrition_reader

    command = "nutrition_reader"
    owner = _require_owner_command_user(request, command)
    dependencies.require_global_command(AuthenticatedPrincipal.for_user(owner))
    dependencies.enforce_command_rate_limit(request, command)
    data = payload or {}
    action = data.get("action")
    if not all(type(v) is str for v in data.values()):
        raise HTTPException(400, "Invalid nutrition pairing request.")
    if (
        action == "pair" and set(data) == {"action", "profile_id", "fingerprint", "confirmation"}
        and re.fullmatch(r"[1-9][0-9]{0,17}", data["profile_id"])
        and re.fullmatch(r"[0-9a-f]{64}", data["fingerprint"].strip())
        and data["confirmation"] == "READ"
    ):
        summary = {"action": "pair", "profile_id": int(data["profile_id"])}
    elif (
        action in {"revoke", "enable_writes", "disable_writes"}
        and set(data) == {"action", "pairing_id", "confirmation"}
        and data["confirmation"] == {
            "revoke": "REVOKE", "enable_writes": "WRITE", "disable_writes": "READ",
        }[action]
    ):
        try:
            pairing_id = UUID(data["pairing_id"])
        except ValueError as exc:
            raise HTTPException(400, "Invalid pairing ID.") from exc
        summary = {"action": action}
    else:
        raise HTTPException(400, "Check the pairing and confirmation.")

    _audit_command_start(request, command, summary)
    try:
        if action == "pair":
            nutrition_reader.pair(
                owner_id=owner.id, profile_id=int(data["profile_id"]), digest=data["fingerprint"].strip(),
            )
            message = "Read-only nutrition access enabled."
        elif action == "revoke":
            nutrition_reader.revoke(pairing_id)
            message = "Browser pairing revoked."
        else:
            enable = action == "enable_writes"
            nutrition_reader.set_write_access(pairing_id=pairing_id, owner_id=owner.id, enable=enable)
            message = "Meal logging and corrections enabled." if enable else "Read-only access restored."
    except ApplicationError as exc:
        _audit_command_failure(request, command, exc)
        raise HTTPException(exc.http_status, exc.message) from exc
    except Exception as exc:
        error = HTTPException(503, "Nutrition pairing unavailable.")
        _audit_command_failure(request, command, error)
        raise error from exc
    _audit_command_success(request, command, summary)
    return JSONResponse({"summary": message}, headers={"Cache-Control": "no-store"})


@router.get("/console/maintenance/apple")
def console_apple_push(request: Request):
    from pete_e.domain.apple_delivery import FEEDS, detail
    from pete_e.infrastructure.apple_push import overview
    from pete_e.infrastructure.postgres_dal import get_pool

    def context(_user):
        try:
            with get_pool().connection() as conn:
                rows = overview(conn)
        except Exception:
            rows = None
        return {"feeds": rows, "labels": FEEDS, "delivery_detail": detail}

    return _render_console(
        request, "maintenance", min_role=ROLE_OWNER,
        template_name="console/apple_push.html", context_loader=context,
    )


@router.post("/console/maintenance/apple/manage")
def console_apple_manage(request: Request, payload: dict[str, Any] | None = None):
    from pete_e.infrastructure.apple_push import FEEDS, Rejected, manage
    from pete_e.infrastructure.postgres_dal import get_pool

    command = "apple_push_manage"
    user = _require_owner_command_user(request, command)
    dependencies.require_global_command(AuthenticatedPrincipal.for_user(user))
    dependencies.enforce_command_rate_limit(request, command)
    data = payload or {}
    if (set(data) != {"profile_id", "feed", "action", "confirmation"}
        or not all(type(v) is str for v in data.values())
        or not re.fullmatch(r"[1-9][0-9]{0,17}", data["profile_id"])):
        raise HTTPException(400, "Invalid Apple Health settings.")
    profile, feed, action = int(data["profile_id"]), data["feed"], data["action"]
    if (action not in {"issue","revoke","direct","dropbox"}
        or (feed not in FEEDS if action in {"issue","revoke"} else feed != "")
        or data["confirmation"] != action.upper()):
        raise HTTPException(400, "Confirm the selected Apple Health action.")
    summary = {"profile_id": profile, "feed": feed, "action": action}
    _audit_command_start(request, command, summary)
    try:
        token = manage(get_pool(),profile,action,feed)
    except Exception as exc:
        error = HTTPException(exc.status,str(exc)) if isinstance(exc,Rejected) else HTTPException(503,"Apple Health settings unavailable.")
        _audit_command_failure(request,command,error)
        raise error from None
    _audit_command_success(request,command,summary)
    body = {"summary": "Saved. Reload to check delivery."}
    if token:
        body = {"summary": "Copy this Authorization value now. It is shown once.", "upload_value": "Bearer " + token}
    return JSONResponse(body,headers={"Cache-Control":"no-store"})


@router.get("/console/maintenance/jefit")
def console_jefit_setup(request: Request):
    from pete_e.infrastructure.jefit_setup import previews
    from pete_e.infrastructure.postgres_dal import get_pool

    def context(user):
        try:
            return {"grants": previews(get_pool(), user)}
        except Exception:
            return {"grants": None}

    return _render_console(
        request, "maintenance", min_role=ROLE_OWNER,
        template_name="console/jefit_setup.html", context_loader=context,
    )


@router.post("/console/maintenance/jefit/activate")
def console_jefit_activate(request: Request, payload: dict[str, Any] | None = None):
    import json
    import subprocess
    from uuid import UUID

    command = "jefit_activate"
    owner = _require_owner_command_user(request, command)
    dependencies.require_global_command(AuthenticatedPrincipal.for_user(owner))
    dependencies.enforce_command_rate_limit(request, command)
    data = payload or {}
    if (set(data) != {"grant", "first", "confirmation"}
            or not all(isinstance(v, str) for v in data.values())
            or data["confirmation"] != "ENABLE JEFIT"):
        raise HTTPException(status_code=400, detail="Confirm the JEFIT activation and date.")
    try:
        grant = str(UUID(data["grant"]))
        first = date.fromisoformat(data["first"]).isoformat()
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid activation details.") from None
    summary = {"first_day": first}
    _audit_command_start(request, command, summary)
    # Only the isolated process may check the protected credential and proof.
    # Revalidate the browser session there. Never put it in argv or job history.
    token = dependencies.session_token_from_request(request)
    try:
        subprocess.run(
            [sys.executable, "-m", "pete_e.cli.jefit_activate"],
            input=json.dumps([token, grant, first]).encode(),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30, check=True,
        )
    except (OSError, subprocess.SubprocessError):
        error = HTTPException(status_code=409, detail="Activation unconfirmed. Reload and check the grant, dates and credential proof.")
        _audit_command_failure(request, command, error)
        raise error from None
    _audit_command_success(request, command, summary)
    return {"summary": f"JEFIT activated from {first}. Check Status after the scheduled reads."}


@router.post("/console/maintenance/run")
def console_run_maintenance(request: Request, payload: dict[str, Any] | None = None):
    from pete_e.infrastructure.maintenance import PACKAGES, execute

    command = "maintenance"
    user = _require_operator_command_user(request, command)
    if not user.is_owner:
        raise HTTPException(status_code=403, detail="Owner access required")
    key = (payload or {}).get("package")
    if not isinstance(key, str) or key not in PACKAGES or set(payload or {}) != {"package"}:
        raise HTTPException(status_code=400, detail="Choose an installed report.")
    package = PACKAGES[key]
    summary = {"package": key, "title": package.title}
    job_id = dependencies.prepare_job_context(request, command)
    correlation_id = get_or_create_correlation_id(request)
    _audit_command_start(request, command, summary)
    try:
        dependencies.enforce_command_rate_limit(request, command)
        dependencies.get_job_service().enqueue_callback(
            job_id=job_id,
            operation=command,
            requester=user,
            request_id=correlation_id,
            correlation_id=correlation_id,
            request_summary=summary,
            auth_scheme=getattr(request.state, "auth_scheme", None),
            callback=lambda: execute(package),
            result_summary_builder=lambda _: package.title,
            result_output_builder=str,
            timeout_seconds=30,
        )
    except Exception as exc:
        _audit_command_failure(request, command, exc)
        raise
    response = {
        "status": "queued",
        "command": command,
        "job_id": job_id,
        "status_url": f"/console/jobs/{job_id}",
        "status_api_url": f"/console/jobs/{job_id}/status",
    }
    _audit_command_success(request, command, {**response, **summary})
    return response


@router.get("/console/operations")
def console_operations(request: Request):
    return _render_console(
        request,
        "operations",
        min_role=ROLE_OPERATOR,
        template_name="console/operations.html",
        context_loader=lambda _user: {"command_cards": _command_cards()},
    )


@router.post("/console/operations/run-sync")
def console_run_sync(request: Request, payload: dict[str, Any] | None = None):
    return _console_sync(request, payload, "sync")


@router.post("/console/operations/run-jefit-sync")
def console_run_jefit_sync(request: Request, payload: dict[str, Any] | None = None):
    return _console_sync(request, payload, "jefit_sync")


def _console_sync(request, payload, command):
    from pete_e.application.jefit_refresh import JefitRefresh

    refresh = JefitRefresh()
    standalone = command == "jefit_sync"
    _require_operator_command_user(request, command)
    _require_command_confirmation(request, command, payload)
    days = _payload_int(payload, "days", 3, min_value=1, max_value=30)
    retries = _payload_int(payload, "retries", 1, min_value=0, max_value=5)
    summary = {} if standalone else {"days": days, "retries": retries}

    def describe(result):
        if standalone:
            return " · ".join(f"{k} — {v}" for k, v in result.source_statuses.items())
        return result.summary_line(days=days)

    def combined():
        kwargs = {"jefit_refresh": refresh} if refresh.statuses else {}
        return run_sync_with_retries(days=days, retries=retries, **kwargs)

    job_id = dependencies.prepare_job_context(request, command)
    correlation_id = get_or_create_correlation_id(request)
    requester = getattr(getattr(request, "state", None), "auth_user", None)
    _audit_command_start(request, command, summary)

    try:
        dependencies.enforce_command_rate_limit(request, command)
        target = dependencies.prepare_profile_command(request, command, summary, payload)
        jobs = dependencies.get_job_service()
        queued = (target.actor.get("workout_phase") or "").startswith("jefit:")
        submit = jobs.enqueue_callback if queued else jobs.run_callback
        result = submit(
            command_target=target,
            job_id=job_id,
            operation=command,
            prepare_callback=refresh.prepare,
            callback=refresh.standalone if standalone else combined,
            requester=requester,
            request_id=correlation_id,
            correlation_id=correlation_id,
            request_summary=summary,
            timeout_seconds=dependencies.DEFAULT_SYNC_TIMEOUT_SECONDS,
            auth_scheme=getattr(getattr(request, "state", None), "auth_scheme", None),
            result_summary_builder=describe,
        )
    except Exception as exc:
        _audit_command_failure(request, command, exc)
        raise

    if queued:
        response = {
            "command": command,
            "status": "queued",
            "job_id": job_id,
            "status_url": f"/console/jobs/{job_id}",
            "status_api_url": f"/console/jobs/{job_id}/status",
            "summary": "Sync queued. JEFIT requests may take several minutes.",
        }
        _audit_command_success(request, command, response)
        return response

    payload_out = {
        "status": "completed",
        "command": command,
        "success": result.success,
        "summary": describe(result),
        "job_id": job_id,
        "status_url": f"/console/jobs/{job_id}",
        "attempts": result.attempts,
        "failed_sources": result.failed_sources,
        "source_statuses": result.source_statuses,
    }
    _audit_command_success(request, command, payload_out)
    return payload_out


@router.post("/console/operations/run-withings-sync")
def console_run_withings_sync(request: Request, payload: dict[str, Any] | None = None):
    command = "withings_sync"
    _require_operator_command_user(request, command)
    _require_command_confirmation(request, command, payload)
    days = _payload_int(payload, "days", 7, min_value=1, max_value=30)
    retries = _payload_int(payload, "retries", 1, min_value=0, max_value=5)
    summary = {"days": days, "retries": retries, "source": "Withings"}
    job_id = dependencies.prepare_job_context(request, command)
    correlation_id = get_or_create_correlation_id(request)
    requester = getattr(getattr(request, "state", None), "auth_user", None)
    _audit_command_start(request, command, summary)

    try:
        dependencies.enforce_command_rate_limit(request, command)
        target = dependencies.prepare_profile_command(request, command, summary, payload)
        result = dependencies.get_job_service().run_callback(
            command_target=target,
            job_id=job_id,
            operation=command,
            callback=lambda: run_withings_only_with_retries(days=days, retries=retries),
            requester=requester,
            request_id=correlation_id,
            correlation_id=correlation_id,
            request_summary=summary,
            timeout_seconds=dependencies.DEFAULT_SYNC_TIMEOUT_SECONDS,
            auth_scheme=getattr(getattr(request, "state", None), "auth_scheme", None),
            result_summary_builder=lambda sync_result: sync_result.summary_line(days=days),
        )
    except Exception as exc:
        _audit_command_failure(request, command, exc)
        raise

    payload_out = {
        "status": "completed",
        "command": command,
        "success": result.success,
        "summary": result.summary_line(days=days),
        "job_id": job_id,
        "status_url": f"/console/jobs/{job_id}",
        "attempts": result.attempts,
        "failed_sources": result.failed_sources,
        "source_statuses": result.source_statuses,
    }
    _audit_command_success(request, command, payload_out)
    return payload_out


@router.post("/console/operations/ingest-apple")
def console_ingest_apple(request: Request, payload: dict[str, Any] | None = None):
    command = "apple_ingest"
    _require_operator_command_user(request, command)
    _require_command_confirmation(request, command, payload)
    summary = {"source": "Apple Health"}
    job_id = dependencies.prepare_job_context(request, command)
    correlation_id = get_or_create_correlation_id(request)
    requester = getattr(getattr(request, "state", None), "auth_user", None)
    _audit_command_start(request, command, summary)

    try:
        dependencies.enforce_command_rate_limit(request, command)
        target = dependencies.prepare_profile_command(request, command, summary, payload)
        result = dependencies.get_job_service().run_callback(
            command_target=target,
            job_id=job_id,
            operation=command,
            callback=run_apple_health_ingest,
            requester=requester,
            request_id=correlation_id,
            correlation_id=correlation_id,
            request_summary=summary,
            timeout_seconds=dependencies.DEFAULT_SYNC_TIMEOUT_SECONDS,
            auth_scheme=getattr(getattr(request, "state", None), "auth_scheme", None),
            result_summary_builder=_apple_ingest_summary,
        )
    except Exception as exc:
        _audit_command_failure(request, command, exc)
        raise

    payload_out = {
        "status": "completed",
        "command": command,
        "success": result.success,
        "summary": _apple_ingest_summary(result),
        "job_id": job_id,
        "status_url": f"/console/jobs/{job_id}",
        "failed_sources": _apple_ingest_failed_sources(result),
        "source_statuses": _apple_ingest_source_statuses(result),
        "import_summary": _apple_ingest_import_summary(result),
        "failure_details": _apple_ingest_failure_details(result),
        "alerts": list(result.alerts),
    }
    _audit_command_success(request, command, payload_out)
    return payload_out


def _deny_programming_request(request, command, summary, payload):
    _audit_command_start(request, command, summary)
    try:
        dependencies.enforce_command_rate_limit(request, command)
        dependencies.prepare_profile_command(request, command, summary, payload)
        raise retired_error()
    except Exception as exc:
        _audit_command_failure(request, command, exc)
        raise


@router.post("/console/operations/generate-plan", include_in_schema=False)
def console_generate_plan(request: Request, payload: dict[str, Any] | None = None):
    command = "plan"
    _require_operator_command_user(request, command)
    _require_command_confirmation(request, command, payload)
    raw_weeks = _payload_value(payload, "weeks", LEGACY_PLAN_WEEKS)
    try:
        if isinstance(raw_weeks, bool) or not isinstance(raw_weeks, (int, str)):
            raise ValueError
        requested_weeks = int(raw_weeks)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="weeks must be an integer") from exc
    weeks = validate_legacy_weeks(requested_weeks)
    start_date = str(_payload_value(payload, "start_date", "")).strip() or None
    try:
        if start_date:
            date.fromisoformat(start_date)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="start_date must use YYYY-MM-DD") from exc

    summary = {"weeks": weeks, "start_date": start_date}
    _deny_programming_request(request, command, summary, payload)


@router.post("/console/operations/run-sunday-review", include_in_schema=False)
def console_run_sunday_review(request: Request, payload: dict[str, Any] | None = None):
    command = "sunday_review"
    _require_operator_command_user(request, command)
    _require_command_confirmation(request, command, payload)

    summary = {"workflow": "scripts.run_sunday_review"}
    _deny_programming_request(request, command, summary, payload)


@router.post("/console/operations/lets-begin", include_in_schema=False)
def console_lets_begin(request: Request, payload: dict[str, Any] | None = None):
    command = "lets_begin"
    _require_operator_command_user(request, command)
    _require_command_confirmation(request, command, payload)
    job_id = dependencies.prepare_job_context(request, command)
    correlation_id = get_or_create_correlation_id(request)

    try:
        start_date = _payload_required_date(payload, "start_date", job_id=job_id, request_id=correlation_id)
    except Exception as exc:
        _audit_command_failure(request, command, exc)
        raise
    _require_start_date_confirmation(
        request,
        command,
        payload,
        start_date,
        job_id=job_id,
        request_id=correlation_id,
    )

    start_date_text = start_date.isoformat()
    summary = {"workflow": "pete lets-begin", "start_date": start_date_text}
    _deny_programming_request(request, command, summary, payload)


@router.get("/console/security")
def console_security(request: Request):
    return _render_console(
        request,
        "security",
        min_role=ROLE_OPERATOR,
        template_name="console/security.html",
    )


@router.post("/console/security/mfa/start")
def console_mfa_start(request: Request, payload: dict[str, Any] | None = None):
    command = "mfa_start"
    user = _require_operator_command_user(request, command)
    try:
        result = dependencies.get_user_service().start_mfa_enrollment(user)
    except ApplicationError as exc:
        _audit_command_failure(request, command, exc)
        raise HTTPException(status_code=exc.http_status, detail={"code": exc.code, "message": exc.message}) from exc
    _audit_command_success(request, command, {"target_user_id": user.id})
    return {
        "success": True,
        "command": command,
        "summary": "MFA enrollment started. Add the secret to an authenticator app, then confirm a 6-digit code.",
        "secret": result["secret"],
        "otp_uri": result["otp_uri"],
        "recovery_codes": result["recovery_codes"],
    }


@router.post("/console/security/mfa/confirm")
def console_mfa_confirm(request: Request, payload: dict[str, Any] | None = None):
    command = "mfa_confirm"
    user = _require_operator_command_user(request, command)
    code = str(_payload_value(payload, "code", "") or "").strip()
    try:
        updated = dependencies.get_user_service().confirm_mfa_enrollment(user, code)
    except ApplicationError as exc:
        _audit_command_failure(request, command, exc)
        raise HTTPException(status_code=exc.http_status, detail={"code": exc.code, "message": exc.message}) from exc
    _audit_command_success(request, command, {"target_user_id": updated.id})
    return {"success": True, "command": command, "summary": "MFA enabled.", "mfa_enabled": updated.mfa_enabled}


@router.post("/console/operations/preview-message")
def console_preview_message(request: Request, payload: dict[str, Any] | None = None):
    command = "message_preview"
    user = _require_operator_command_user(request, command)
    message_type = str(_payload_value(payload, "message_type", "plan")).strip()
    if message_type not in MESSAGE_TYPES:
        raise HTTPException(status_code=400, detail="message_type must be summary, trainer, or plan")
    selected_message_type = MessageType(message_type)

    summary = {"message_type": message_type, "send": False}
    job_id = dependencies.prepare_job_context(request, command)
    correlation_id = get_or_create_correlation_id(request)
    _audit_command_start(request, command, summary)
    try:
        dependencies.enforce_command_rate_limit(request, command)
        target = dependencies.prepare_profile_command(request, command, summary, payload)
        dependencies.get_job_service().enqueue_callback(
            command_target=target,
            job_id=job_id,
            operation=command,
            callback=lambda: _generate_console_message_preview(selected_message_type),
            requester=user,
            request_id=correlation_id,
            correlation_id=correlation_id,
            request_summary=summary,
            timeout_seconds=dependencies.DEFAULT_PROCESS_TIMEOUT_SECONDS,
            auth_scheme=getattr(getattr(request, "state", None), "auth_scheme", None),
            result_summary_builder=_console_message_preview_summary,
            result_output_builder=lambda result: result.message,
        )
    except Exception as exc:
        _audit_command_failure(request, command, exc)
        raise

    response = {
        "status": "queued",
        "command": command,
        "success": True,
        "summary": "Message preview queued.",
        "message_type": message_type,
        "job_id": job_id,
        "request_id": correlation_id,
        "status_url": f"/console/jobs/{job_id}",
        "status_api_url": f"/console/jobs/{job_id}/status",
    }
    _audit_command_success(request, command, response)
    return response


@router.post("/console/operations/resend-message")
def console_resend_message(request: Request, payload: dict[str, Any] | None = None):
    command = "message_resend"
    user = _require_operator_command_user(request, command)
    _require_command_confirmation(request, command, payload)
    message_type = str(_payload_value(payload, "message_type", "plan")).strip()
    if message_type not in MESSAGE_TYPES:
        raise HTTPException(status_code=400, detail="message_type must be summary, trainer, or plan")

    summary = {"message_type": message_type}
    job_id = dependencies.prepare_job_context(request, command)
    correlation_id = get_or_create_correlation_id(request)
    _audit_command_start(request, command, summary)
    try:
        dependencies.enforce_command_rate_limit(request, command)
        target = dependencies.prepare_profile_command(request, command, summary, payload)
        dependencies.get_job_service().enqueue_subprocess(
            command_target=target,
            job_id=job_id,
            operation=command,
            command=dependencies.pete_cli_command("message", f"--{message_type}", "--send"),
            requester=user,
            request_id=correlation_id,
            correlation_id=correlation_id,
            request_summary=summary,
            timeout_seconds=dependencies.DEFAULT_PROCESS_TIMEOUT_SECONDS,
            auth_scheme=getattr(getattr(request, "state", None), "auth_scheme", None),
        )
    except Exception as exc:
        _audit_command_failure(request, command, exc)
        raise

    response = {
        "status": "queued",
        "command": command,
        "job_id": job_id,
        "status_url": f"/console/jobs/{job_id}",
        "status_api_url": f"/console/jobs/{job_id}/status",
        **summary,
    }
    _audit_command_success(request, command, response)
    return response


def _run_morning_report_command(
    request: Request,
    payload: dict[str, Any] | None,
    *,
    command: str,
    user: AuthUser,
    send: bool,
    default_code: str,
    default_message: str,
) -> dict[str, Any]:
    job_id = dependencies.prepare_job_context(request, command)
    correlation_id = get_or_create_correlation_id(request)

    try:
        target_date = _payload_optional_date(payload, "target_date")
        summary = {
            "target_date": target_date.isoformat() if target_date else None,
            "send": send,
        }
        _audit_command_start(request, command, summary)
        dependencies.enforce_command_rate_limit(request, command)
        target = dependencies.prepare_profile_command(request, command, summary, payload)
        result = dependencies.get_job_service().run_callback(
            command_target=target,
            job_id=job_id,
            operation=command,
            callback=lambda: dependencies.get_morning_report_operation().execute(
                target_date=target_date,
                send=send,
            ),
            requester=user,
            request_id=correlation_id,
            correlation_id=correlation_id,
            request_summary=summary,
            timeout_seconds=dependencies.DEFAULT_PROCESS_TIMEOUT_SECONDS,
            auth_scheme=getattr(getattr(request, "state", None), "auth_scheme", None),
            result_summary_builder=_morning_report_result_summary,
        )
    except Exception as exc:
        _audit_command_failure(request, command, exc)
        raise _morning_report_failure(
            exc=exc,
            job_id=job_id,
            request_id=correlation_id,
            default_code=default_code,
            default_message=default_message,
        ) from exc

    response = {
        "status": "completed",
        "command": command,
        "success": result.success,
        "summary": result.summary_line(),
        "report": result.report,
        "sent": result.sent,
        "target_date": result.target_date,
        "job_id": job_id,
        "request_id": correlation_id,
        "status_url": f"/console/jobs/{job_id}",
    }
    _audit_command_success(request, command, response)
    return response


@router.post("/console/operations/morning-report-preview")
def console_preview_morning_report(request: Request, payload: dict[str, Any] | None = None):
    command = "morning_report_preview"
    user = _require_operator_command_user(request, command)
    return _run_morning_report_command(
        request,
        payload,
        command=command,
        user=user,
        send=False,
        default_code="morning_report_preview_failed",
        default_message="Morning report preview failed.",
    )


@router.post("/console/operations/morning-report-send")
def console_send_morning_report(request: Request, payload: dict[str, Any] | None = None):
    command = "morning_report_send"
    user = _require_operator_command_user(request, command)
    _require_command_confirmation(request, command, payload)
    return _run_morning_report_command(
        request,
        payload,
        command=command,
        user=user,
        send=True,
        default_code="morning_report_send_failed",
        default_message="Morning report send failed.",
    )


@router.post("/console/operations/run-deploy")
def console_run_deploy(request: Request, payload: dict[str, Any] | None = None):
    command = "deploy"
    user = _require_operator_command_user(request, command)
    if not user.is_owner:
        raise HTTPException(status_code=403, detail="Deploy can only be triggered by an owner user")
    _require_command_confirmation(request, command, payload)

    summary = {"source": "web_console_owner_manual"}
    job_id = dependencies.prepare_job_context(request, command)
    correlation_id = get_or_create_correlation_id(request)
    _audit_command_start(request, command, summary)

    try:
        dependencies.enforce_command_rate_limit(request, command)
        dependencies.get_job_service().dispatch_external(
            job_id=job_id,
            operation=command,
            dispatch_command=dependencies.configured_deploy_dispatch_command(job_id),
            requester=user,
            request_id=correlation_id,
            correlation_id=correlation_id,
            request_summary=summary,
            auth_scheme=getattr(getattr(request, "state", None), "auth_scheme", None),
            dispatch_timeout_seconds=dependencies.settings.PETEEEBOT_DEPLOY_DISPATCH_TIMEOUT_SECONDS,
        )
    except Exception as exc:
        _audit_command_failure(request, command, exc)
        raise

    response = {
        "status": "queued",
        "command": command,
        "job_id": job_id,
        "status_url": f"/console/jobs/{job_id}",
        "status_api_url": f"/console/jobs/{job_id}/status",
        **summary,
    }
    _audit_command_success(request, command, response)
    return response


@router.get("/console/admin")
def console_admin(request: Request):
    return _render_console(
        request,
        "admin",
        min_role=ROLE_OWNER,
        template_name="console/admin.html",
        context_loader=lambda _user: {"users": _admin_users()},
    )


def _admin_users() -> list[AuthUser]:
    service = dependencies.get_user_service()
    loader = getattr(service, "list_users", None)
    if callable(loader):
        return list(loader())
    current = getattr(service, "user", None)
    return [current] if isinstance(current, AuthUser) else []


def _require_owner_command_user(request: Request, command: str) -> AuthUser:
    try:
        return _require_console_role(request, ROLE_OWNER, require_csrf=True)
    except HTTPException as exc:
        dependencies.audit_command_event(
            request,
            command=command,
            outcome="authorization_denied",
            summary={"status_code": exc.status_code},
            level="WARNING",
        )
        raise


@router.post("/console/admin/users")
def console_admin_create_user(request: Request, payload: dict[str, Any] | None = None):
    command = "admin_create_user"
    owner = _require_owner_command_user(request, command)
    cleaned = _clean_form_payload(payload)
    try:
        user = dependencies.get_user_service().create_user(
            username=str(cleaned.get("username") or ""),
            email=str(cleaned.get("email")) if cleaned.get("email") else None,
            display_name=str(cleaned.get("display_name")) if cleaned.get("display_name") else None,
            password=str(cleaned.get("password") or ""),
            roles=_selected_roles(cleaned),
        )
    except ApplicationError as exc:
        _audit_command_failure(request, command, exc)
        raise HTTPException(status_code=exc.http_status, detail={"code": exc.code, "message": exc.message}) from exc
    _audit_command_success(
        request,
        command,
        {"target_user_id": user.id, "target_username": user.username, "roles": list(user.roles), "owner_user_id": owner.id},
    )
    return {"success": True, "command": command, "summary": "User created.", "user": _auth_user_payload(user)}


@router.post("/console/admin/users/{user_id}/roles")
def console_admin_update_roles(user_id: int, request: Request, payload: dict[str, Any] | None = None):
    command = "admin_update_roles"
    owner = _require_owner_command_user(request, command)
    try:
        user = dependencies.get_user_service().set_user_roles(user_id=user_id, roles=_selected_roles(payload))
    except ApplicationError as exc:
        _audit_command_failure(request, command, exc)
        raise HTTPException(status_code=exc.http_status, detail={"code": exc.code, "message": exc.message}) from exc
    _audit_command_success(
        request,
        command,
        {"target_user_id": user.id, "target_username": user.username, "roles": list(user.roles), "owner_user_id": owner.id},
    )
    return {"success": True, "command": command, "summary": "Roles updated.", "user": _auth_user_payload(user)}


@router.post("/console/admin/users/{user_id}/deactivate")
def console_admin_deactivate_user(user_id: int, request: Request, payload: dict[str, Any] | None = None):
    command = "admin_deactivate_user"
    owner = _require_owner_command_user(request, command)
    try:
        user = dependencies.get_user_service().deactivate_user(user_id=user_id)
    except ApplicationError as exc:
        _audit_command_failure(request, command, exc)
        raise HTTPException(status_code=exc.http_status, detail={"code": exc.code, "message": exc.message}) from exc
    _audit_command_success(
        request,
        command,
        {"target_user_id": user.id, "target_username": user.username, "owner_user_id": owner.id},
    )
    return {"success": True, "command": command, "summary": "User deactivated.", "user": _auth_user_payload(user)}


@router.post("/console/admin/users/{user_id}/mfa-reset")
def console_admin_reset_mfa(user_id: int, request: Request, payload: dict[str, Any] | None = None):
    command = "admin_reset_mfa"
    owner = _require_owner_command_user(request, command)
    try:
        user = dependencies.get_user_service().disable_mfa(user_id=user_id)
    except ApplicationError as exc:
        _audit_command_failure(request, command, exc)
        raise HTTPException(status_code=exc.http_status, detail={"code": exc.code, "message": exc.message}) from exc
    _audit_command_success(
        request,
        command,
        {"target_user_id": user.id, "target_username": user.username, "owner_user_id": owner.id},
    )
    return {"success": True, "command": command, "summary": "MFA reset for user.", "user": _auth_user_payload(user)}


def _auth_user_payload(user: AuthUser) -> dict[str, Any]:
    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "display_name": user.display_name,
        "roles": list(user.roles),
        "is_active": user.is_active,
        "mfa_enabled": user.mfa_enabled,
    }


def _authorized_job(job_id, user):
    job = _require_job(job_id)
    if job.operation == "maintenance" and not user.is_owner:
        raise HTTPException(status_code=404, detail="Job not found")
    principal = AuthenticatedPrincipal.for_user(user)
    if getattr(job, "command_target_id", None):
        from pete_e.infrastructure.command_target_repository import CommandTargetRepository
        try:
            CommandTargetRepository().authorize_visibility(job.command_target_id, principal)
        except ApplicationError as exc:
            raise HTTPException(status_code=404, detail="Job not found") from exc
    else:
        dependencies.require_global_read(principal)
    return job


def _visible_jobs(user, *, current=False, limit=25):
    jobs = (dependencies.get_job_service().list_current_jobs(limit=limit) if current
            else dependencies.get_job_service().list_recent_jobs(limit=limit))
    visible = []
    for job in jobs:
        try:
            visible.append(_authorized_job(job.id, user))
        except (ApplicationError, HTTPException):
            continue
    return visible


def _require_job(job_id: str):
    job = dependencies.get_job_service().get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@router.post("/console/coach/approve")
def approve_coach_input(request: Request, payload: dict[str, Any]):
    from pete_e.application.coach_approvals import Approval
    from pete_e.infrastructure.coach_approvals import approve

    if "authorization" in request.headers or "x-api-key" in request.headers:
        raise HTTPException(403, "Owner session required")
    owner = _require_owner_command_user(request, "approve_coach_input")
    profile_id = dependencies.settings.PETEEEBOT_COACH_PROFILE_ID
    if not profile_id:
        raise HTTPException(403, "Profile unavailable")
    try:
        approval = Approval.model_validate(payload)
        approve(dependencies.get_dal().pool, owner.id, profile_id, approval)
    except ValueError:
        raise HTTPException(422, "Invalid or conflicting approval") from None
    return {"approved": True, "request_id": approval.request_id}
