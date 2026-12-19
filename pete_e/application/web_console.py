"""Read models for the server-rendered operator console."""

from __future__ import annotations

import csv
from datetime import date, datetime, timedelta, timezone
from importlib.util import find_spec
import json
import math
import re
from typing import Any, Callable

from fastapi import HTTPException

from pete_e.application.connection_summary import health_rows
from pete_e import trend_timing
from pete_e.application.trend_history import CHART_WINDOWS, HISTORY_DAYS
from pete_e.config import settings
from pete_e.domain.auth import AuthenticatedPrincipal
from pete_e.infrastructure.cron_manager import CRON_CSV


def current_week_start(target_date: date) -> date:
    return target_date - timedelta(days=target_date.weekday())


def _error_payload(exc: Exception) -> dict[str, Any]:
    message = str(exc).strip() or exc.__class__.__name__
    return {"status": "unavailable", "error": message}


def _safe_load(
    loader: Callable[[], dict[str, Any]], fallback: dict[str, Any], *, trend_stage: str | None = None
) -> dict[str, Any]:
    try:
        if trend_stage:
            with trend_timing.measure(trend_stage, stage=True):
                payload = loader()
        else:
            payload = loader()
    except Exception as exc:
        payload = _error_payload(exc)
    return payload if isinstance(payload, dict) else fallback


def _source_rows(source_statuses: dict[str, Any] | None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for name, raw_status in sorted((source_statuses or {}).items()):
        if name.casefold() == "wger":
            continue
        status = _display_sync_source_status(raw_status)
        rows.append(
            {
                "name": str(name),
                "status": status,
                "tone": "ok" if status.lower() in {"current","ok","success","direct"} else "danger",
            }
        )
    return rows


def _display_sync_source_status(raw_status: Any) -> str:
    status = str(raw_status or "unknown").strip()
    status = status.replace("\\n", "\n").splitlines()[0].strip()
    status = status.rstrip('"} ]')
    return status or "unknown"


def _metric_value(payload: dict[str, Any], key: str) -> Any:
    entry = ((payload.get("metrics") or {}).get(key) or {})
    return entry.get("value")


def _coerce_iso_date(value: Any) -> date | None:
    if hasattr(value, "isoformat") and isinstance(value, date):
        return value
    if isinstance(value, str):
        candidate = value.strip()
        if not candidate:
            return None
        try:
            return date.fromisoformat(candidate)
        except ValueError:
            return None
    return None


def _format_date_ddmmyyyy(value: Any) -> str:
    parsed = _coerce_iso_date(value)
    return parsed.strftime("%d/%m/%Y") if parsed else str(value or "-")


def _format_day_name(value: Any) -> str:
    parsed = _coerce_iso_date(value)
    return parsed.strftime("%A") if parsed else str(value or "-")


_TEXT_LOG_RE = re.compile(r"^\[(?P<timestamp>[^\]]+)\]\s+\[(?P<level>[^\]]+)\]\s+\[(?P<tag>[^\]]+)\]\s+(?P<message>.*)$")


def _string_or_none(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _nested_log_value(payload: dict[str, Any], key: str) -> Any:
    if payload.get(key) is not None:
        return payload.get(key)
    for container_key in ("correlation", "summary"):
        container = payload.get(container_key)
        if isinstance(container, dict) and container.get(key) is not None:
            return container.get(key)
    return None


def _log_time(row: dict[str, Any]) -> datetime:
    try:
        stamp = datetime.fromisoformat(row["timestamp"] or "")
        return stamp.astimezone(timezone.utc) if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)
    except (ValueError, OverflowError):
        return datetime.min.replace(tzinfo=timezone.utc)


def _parse_log_row(line: str) -> dict[str, Any]:
    try:
        payload = json.loads(line)
    except json.JSONDecodeError:
        payload = None

    if isinstance(payload, dict):
        return {
            "timestamp": _string_or_none(payload.get("timestamp")),
            "request_id": _string_or_none(_nested_log_value(payload, "request_id")),
            "job_id": _string_or_none(_nested_log_value(payload, "job_id")),
            "level": _string_or_none(payload.get("level")) or "-",
            "tag": _string_or_none(payload.get("tag")) or "-",
            "outcome": _string_or_none(_nested_log_value(payload, "outcome")),
            "message": _string_or_none(payload.get("message")) or line,
            "raw": line,
            "structured": True,
        }

    match = _TEXT_LOG_RE.match(line)
    if match:
        return {
            "timestamp": match.group("timestamp"),
            "request_id": None,
            "job_id": None,
            "level": match.group("level").strip() or "-",
            "tag": match.group("tag").strip() or "-",
            "outcome": None,
            "message": match.group("message").strip(),
            "raw": line,
            "structured": False,
        }

    return {
        "timestamp": None,
        "request_id": None,
        "job_id": None,
        "level": "-",
        "tag": "-",
        "outcome": None,
        "message": line,
        "raw": line,
        "structured": False,
    }


def _matches_filter(value: Any, expected: str | None) -> bool:
    if not expected:
        return True
    return str(value or "").strip().lower() == expected.strip().lower()


def _to_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _display_number(value: float | int | None) -> float | int | None:
    if value is None:
        return None
    rounded = round(float(value), 1)
    return int(rounded) if rounded.is_integer() else rounded
    """Perform display number."""


def _format_number(value: Any, *, decimals: int = 1) -> str:
    num = _to_float(value)
    if num is None:
        return "Missing"
    if decimals <= 0:
        return str(int(round(num)))
    return f"{num:.{decimals}f}"


def _format_minutes_for_snapshot(value: Any) -> tuple[str, str]:
    minutes = _to_float(value)
    if minutes is None:
        return "Missing", "min"
    if minutes >= 60:
        return f"{minutes / 60:.1f}", "h"
    return _format_number(minutes, decimals=0), "min"


def _metric_label(metric_key: str) -> str:
    return metric_key.replace("_", " ").strip().title()


def _build_metric_catalog(rows: list[dict[str, Any]]) -> list[dict[str, str]]:
    metric_names: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        for key, value in row.items():
            if key == "date":
                continue
            if _to_float(value) is not None:
                metric_names.add(str(key))
    return [{"key": key, "label": _metric_label(key)} for key in sorted(metric_names)]


def _aggregate_plan_preview_rows(rows: list[Any]) -> list[dict[str, Any]]:
    grouped: dict[tuple[Any, Any, str, Any, Any], dict[str, Any]] = {}
    order: list[tuple[Any, Any, str, Any, Any]] = []

    for position, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        exercise_name = str(row.get("exercise_name") or row.get("name") or "Planned session").strip()
        details = row.get("details") or {}
        canonical = isinstance(details, dict) and "performance" in details
        if canonical:
            from pete_e.domain.performance_display import description
            exercise_name += " · " + description(details, row.get("sets"), row.get("reps"))
        rest = details.get("rest_policy", {}) if isinstance(details, dict) else {}
        key = (row.get("workout_date") or row.get("date"), row.get("day_of_week"),
               f"performance:{position}" if canonical else exercise_name,
               rest.get("group"), rest.get("seconds"))
        if key not in grouped:
            grouped[key] = {
                **row,
                "exercise_name": exercise_name,
                **({"rest_seconds": rest["seconds"], "rest_group": rest["group"]} if rest else {}),
                "_sets_total": 0.0,
                "_reps_total": 0.0,
                "_volume_total": 0.0,
                "_has_sets": False,
                "_has_reps": False,
                "_has_weight": False,
                "_row_count": 0,
            }
            order.append(key)

        target = grouped[key]
        target["_row_count"] += 1
        sets = _to_float(row.get("sets"))
        reps = _to_float(row.get("reps"))
        weight = _to_float(row.get("target_weight_kg"))

        from pete_e.domain.performance_display import sides
        rule = details["performance"] if canonical else {}
        count = len(sides(rule))
        if sets is not None and sets > 0:
            target["_sets_total"] += sets * count
            target["_has_sets"] = True
        if reps is not None and reps > 0:
            target["_has_reps"] = True
            target["_reps_total"] += (sets if sets is not None and sets > 0 else 1.0) * reps * count
        if weight is not None:
            target["_has_weight"] = True
            current_max = _to_float(target.get("max_target_weight_kg"))
            target["max_target_weight_kg"] = weight if current_max is None else max(current_max, weight)
            if sets is not None and sets > 0 and reps is not None and reps > 0:
                target["_volume_total"] += sets * reps * weight * count

    preview_rows: list[dict[str, Any]] = []
    for key in order:
        row = grouped[key]
        row["sets"] = _display_number(row["_sets_total"]) if row["_has_sets"] else None
        row["reps"] = _display_number(row["_reps_total"]) if row["_has_reps"] else None
        row["target_weight_kg"] = round(row["max_target_weight_kg"], 2) if row["_has_weight"] else None
        row["max_target_weight_kg"] = row["target_weight_kg"]
        row["target_volume_kg"] = _display_number(row["_volume_total"]) if row["_volume_total"] > 0 else None
        row["source_row_count"] = row["_row_count"]
        for temp_key in (
            "_sets_total",
            "_reps_total",
            "_volume_total",
            "_has_sets",
            "_has_reps",
            "_has_weight",
            "_row_count",
        ):
            row.pop(temp_key, None)
        preview_rows.append(row)

    return preview_rows


class WebConsoleReadModel:
    """Composes existing read services into UI-focused page payloads."""

    def __init__(
        self,
        *,
        metrics_service: Any,
        nutrition_service: Any,
        plan_service: Any,
        status_service: Any,
        profile_service: Any | None = None,
    ) -> None:
        self._metrics_service = metrics_service
        self._nutrition_service = nutrition_service
        self._plan_service = plan_service
        self._status_service = status_service
        self._profile_service = profile_service

    def status(
        self,
        *,
        target_date: date,
        timeout: float,
        principal: AuthenticatedPrincipal,
    ) -> dict[str, Any]:
        health = _safe_load(
            lambda: self._health_checks(timeout),
            {"ok": False, "checks": [], "status": "unavailable"},
        )
        coach_state = _safe_load(
            lambda: self._metrics_service.coach_state(
                target_date.isoformat(), principal=principal
            ),
            {"data_quality": {"status": "unavailable"}},
        )
        sync_outcome = _safe_load(
            lambda: self._last_sync_outcome(),
            {"status": "missing", "source_statuses": {}, "failed_sources": []},
        )
        sync_outcome["source_rows"] = _source_rows(sync_outcome.get("source_statuses"))

        return {
            "date": target_date.isoformat(),
            "health": health,
            "jefit": _safe_load(
                lambda: self._metrics_service.training_dashboard(
                    principal=principal, target_date=target_date
                ),
                {"state": "unavailable"},
            ),
            "sync_freshness": coach_state.get("data_quality") or {},
            "last_sync": sync_outcome,
        }

    def plan(
        self,
        *,
        target_date: date,
        week_view: str = "current",
        principal: AuthenticatedPrincipal,
    ) -> dict[str, Any]:
        if self._profile_service is None:
            raise RuntimeError("Profile service unavailable")
        try:
            return self._metrics_service.training_dashboard(
                principal=principal, target_date=target_date, include_plan=True
            )
        except Exception:
            return {
                "state": "unavailable",
                "error": "Could not load JEFIT training data.",
            }

    def snapshots(
        self, *, target_date: date, principal: AuthenticatedPrincipal
    ) -> dict[str, Any]:
        coach_state = _safe_load(
            lambda: self._metrics_service.coach_state(target_date.isoformat(), principal=principal),
            {"summary": {}, "derived": {}, "baselines": {}, "data_quality": {"status": "unavailable"}},
            trend_stage="coach",
        )
        daily_summary = _safe_load(
            lambda: self._metrics_service.daily_summary_for_profile(
                target_date.isoformat(),
                principal=principal,
            ),
            {"metrics": {}, "data_quality": {"status": "unavailable"}},
            trend_stage="daily",
        )

        baselines = coach_state.get("baselines") or {}
        derived = coach_state.get("derived") or {}
        sleep_value_display, sleep_unit_display = _format_minutes_for_snapshot(
            baselines.get("sleep_avg_7d_minutes") or _metric_value(daily_summary, "sleep_asleep_minutes")
        )
        snapshots = [
            {
                "label": "Weight",
                "value": _format_number(
                    baselines.get("weight_avg_7d_kg") or _metric_value(daily_summary, "weight_kg"),
                    decimals=1,
                ),
                "unit": "kg",
                "comparison": "7d average",
                "delta": _format_number(derived.get("weight_rate_pct_bw_per_week"), decimals=2),
                "delta_label": "% BW/week",
            },
            {
                "label": "Sleep",
                "value": sleep_value_display,
                "unit": sleep_unit_display,
                "comparison": "7d average",
                "delta": _format_number(derived.get("sleep_debt_7d_minutes"), decimals=0),
                "delta_label": "sleep debt",
            },
            {
                "label": "HRV",
                "value": _format_number(
                    baselines.get("hrv_avg_7d_ms") or _metric_value(daily_summary, "hrv_sdnn_ms"),
                    decimals=1,
                ),
                "unit": "ms",
                "comparison": "7d average",
                "delta": _format_number(derived.get("hrv_delta_vs_28d_ms"), decimals=1),
                "delta_label": "vs 28d",
            },
            {
                "label": "Volume",
                "value": _format_number(
                    derived.get("strength_load_7d_kg") if derived.get("strength_load_7d_kg") is not None else _metric_value(daily_summary, "strength_volume_kg"),
                    decimals=0,
                ),
                "unit": "kg",
                "comparison": "observed strength 7d",
                "delta": _format_number(derived.get("run_load_7d_km"), decimals=1),
                "delta_label": "run km 7d",
            },
        ]
        return {
            "date": target_date.isoformat(),
            "summary": coach_state.get("summary") or {},
            "snapshot_unavailable": bool(coach_state.get("error") or daily_summary.get("error")),
            "snapshots": snapshots,
            "data_quality": coach_state.get("data_quality") or daily_summary.get("data_quality") or {},
        }

    def trends(self, *, target_date: date, principal: AuthenticatedPrincipal) -> dict[str, Any]:
        return {
            **self.trend_chart(target_date=target_date, principal=principal),
            **self.snapshots(target_date=target_date, principal=principal),
        }

    def trend_chart(
        self, *, target_date: date, principal: AuthenticatedPrincipal, days: int | None = None,
    ) -> dict[str, Any]:
        # Preserve the full inclusive legacy window for the server-rendered fallback.
        if days is not None and days not in CHART_WINDOWS:
            raise ValueError("Unsupported chart window")
        start = target_date - timedelta(days=HISTORY_DAYS if days is None else days - 1)
        history = _safe_load(
            lambda: {
                "rows": list(
                    self._metrics_service.health_history_for_profile(
                        start,
                        target_date,
                        principal=principal,
                    )
                    or []
                )
            },
            {"rows": []},
            trend_stage="history",
        )
        trend_rows = history.get("rows", [])
        series: list[dict[str, Any]] = []
        for row in trend_rows:
            if not isinstance(row, dict):
                continue
            row_date = _coerce_iso_date(row.get("date"))
            if isinstance(row_date, datetime):
                row_date = row_date.date()
            if not isinstance(row_date, date):
                continue
            if days is not None and not start <= row_date <= target_date:
                continue
            entry: dict[str, Any] = {"date": row_date.isoformat()}
            for key, value in row.items():
                if key == "date":
                    continue
                numeric_value = _to_float(value)
                if numeric_value is not None and math.isfinite(numeric_value):
                    entry[str(key)] = numeric_value
            if len(entry) > 1:
                series.append(entry)
        series.sort(key=lambda item: str(item["date"]))

        catalog = _build_metric_catalog(series)
        # Avoid repeating long metric names on every day of a dense chart.
        chart = {"series": series, "metrics": catalog}
        if len(series) >= 28 and sum(len(row) - 1 for row in series) > len(series) * len(catalog) / 3:
            chart = {
                "metrics": catalog,
                "days": [[row["date"], *(row.get(m["key"]) for m in catalog)] for row in series],
            }
        return {
            "series": series,
            "chart": chart,
            "history_unavailable": bool(history.get("error")),
            "metric_catalog": catalog,
        }

    def nutrition(
        self,
        *,
        target_date: date,
        principal: AuthenticatedPrincipal,
        include_logs: bool = True,
    ) -> dict[str, Any]:
        if self._profile_service is None:
            raise RuntimeError("Profile service is required for nutrition reads")
        profile = self._profile_service.resolve_profile(None, principal=principal)
        summary = _safe_load(
            lambda: self._nutrition_service.daily_summary_for_profile(
                profile.id,
                target_date.isoformat(),
            ),
            {
                "date": target_date.isoformat(),
                "meals_logged": 0,
                "source_breakdown": {},
                "confidence_breakdown": {},
                "data_quality": {"status": "unavailable"},
            },
        )
        if not include_logs:
            return summary
        logs = _safe_load(
            lambda: {
                "rows": self._nutrition_service.daily_logs_for_profile(
                    profile.id,
                    target_date.isoformat(),
                    limit=25,
                )
            },
            {"rows": []},
        ).get("rows", [])
        summary["logs"] = logs
        return summary

    def alerts(self, *, lines: int = 500, severity: str | None = None, alert_type: str | None = None) -> dict[str, Any]:
        log_view = self.logs(lines=lines, tag="ALERT", outcome=None)
        rows: list[dict[str, Any]] = []
        active_keys: set[tuple[str, str]] = set()
        for row in log_view.get("rows", []):
            raw = row.get("raw")
            if not raw:
                continue
            try:
                payload = json.loads(str(raw))
            except json.JSONDecodeError:
                continue
            if not isinstance(payload, dict) or payload.get("event") != "alert_event":
                continue
            alert = _alert_from_log_payload(payload)
            if not _matches_filter(alert.get("severity"), severity) or not _matches_filter(alert.get("type"), alert_type):
                continue
            rows.append(alert)
            if alert.get("outcome") == "emitted":
                active_keys.add((str(alert.get("type")), str(alert.get("severity"))))
        return {
            "status": log_view.get("status", "observed"),
            "filters": {"severity": severity or "", "type": alert_type or ""},
            "rows": rows,
            "active_rows": [row for row in rows if (str(row.get("type")), str(row.get("severity"))) in active_keys],
        }

    def scheduler(self) -> dict[str, Any]:
        rows: list[dict[str, Any]] = []
        path = CRON_CSV
        try:
            with path.open(encoding="utf-8") as handle:
                for row in csv.DictReader(handle):
                    name = (row.get("name") or "").strip()
                    if not name or name.startswith("#"):
                        continue
                    enabled = (row.get("enabled") or "").strip().lower() == "true"
                    command = row.get("command") or ""
                    status = "enabled" if enabled else "disabled"
                    tone = "ok" if enabled else "neutral"
                    if enabled and _cron_command_target_missing(command):
                        status = "missing target"
                        tone = "danger"
                    rows.append(
                        {
                            "name": name,
                            "schedule": row.get("schedule") or "",
                            "command": command,
                            "enabled": enabled,
                            "status": status,
                            "tone": tone,
                        }
                    )
        except Exception as exc:
            return {"status": "unavailable", "error": str(exc), "rows": [], "path": str(path)}

        return {
            "status": "observed",
            "path": str(path),
            "rows": rows,
            "enabled_count": sum(1 for row in rows if row["enabled"]),
            "missing_count": sum(1 for row in rows if row["tone"] == "danger"),
        }

    def logs(self, *, lines: int, tag: str | None = None, outcome: str | None = None) -> dict[str, Any]:
        try:
            requested_lines = int(lines)
        except (TypeError, ValueError):
            requested_lines = 200
        safe_lines = max(1, min(requested_lines, 1000))
        try:
            from pete_e.api_routes.logs_webhooks import read_recent_log_lines

            payload = read_recent_log_lines(safe_lines)
        except HTTPException as exc:
            return {
                "status": "unavailable",
                "error": str(exc.detail),
                "path": None,
                "requested_lines": safe_lines,
                "filters": {"tag": tag or "", "outcome": outcome or ""},
                "rows": [],
                "returned_count": 0,
            }

        raw_lines = [str(line) for line in payload.get("lines", [])]
        rows = [_parse_log_row(line) for line in raw_lines]
        rows = [
            row
            for row in rows
            if _matches_filter(row.get("tag"), tag) and _matches_filter(row.get("outcome"), outcome)
        ]
        rows.sort(key=_log_time, reverse=True)
        return {
            "status": "observed",
            "path": payload.get("path"),
            "requested_lines": safe_lines,
            "filters": {"tag": tag or "", "outcome": outcome or ""},
            "rows": rows,
            "returned_count": len(rows),
        }

    def _health_checks(self, timeout: float) -> dict[str, Any]:
        cached = getattr(self._status_service, "run_checks_cached", None)
        results = (
            cached(timeout, cache_seconds=settings.PETEEEBOT_DEEP_STATUS_CACHE_SECONDS)
            if callable(cached)
            else self._status_service.run_checks(timeout=timeout)
        )
        checks = [
            {
                "name": result.name,
                "ok": bool(result.ok),
                "detail": result.detail,
                "tone": "ok" if result.ok else "danger",
            }
            for result in results
        ]
        return {"ok": all(check["ok"] for check in checks), "checks": checks}

    def connections(self, principal: AuthenticatedPrincipal) -> dict[str, Any]:
        training = _safe_load(lambda: self._metrics_service.training_dashboard(
            principal=principal, target_date=date.today()
        ), {})
        outcomes = {
            "ok": ("Synced", "ok"),
            "current": ("Current", "ok"),
            "failed": ("Sync failed", "danger"),
            "partial": ("Partial sync", "neutral"),
            "stale": ("Out of date", "neutral"),
            "unavailable": ("Unavailable", "neutral"),
        }
        label, tone = outcomes.get(str(training.get("state")).lower(), ("Unavailable", "neutral"))
        rows = [dict(name="JEFIT", icon="plan", label=label, tone=tone, synced=training.get("synced"))]
        if principal.is_owner:
            try:
                profile = self._profile_service.resolve_profile(None, principal=principal)
                evidence = self._status_service.health_deliveries(profile, principal=principal)
                rows.extend(health_rows(evidence, profile.timezone))
            except Exception:
                rows.extend(
                    dict(name=name, icon=icon, label="Unavailable", tone="neutral")
                    for name, icon in (("Apple Health", "HRV"), ("Withings", "Weight"))
                )
        return {"rows": rows}

    def _last_sync_outcome(self) -> dict[str, Any]:
        loader = getattr(self._status_service, "last_sync_outcome", None)
        if callable(loader):
            return loader()
        return {"status": "missing", "source_statuses": {}, "failed_sources": []}


def _alert_from_log_payload(payload: dict[str, Any]) -> dict[str, Any]:
    summary = payload.get("summary") if isinstance(payload.get("summary"), dict) else {}
    return {
        "timestamp": payload.get("timestamp"),
        "severity": payload.get("severity") or "-",
        "type": payload.get("alert_type") or "-",
        "title": payload.get("title") or payload.get("message") or "-",
        "summary": summary.get("message") or payload.get("message") or "-",
        "outcome": payload.get("outcome") or "-",
        "dedupe_key": payload.get("dedupe_key"),
        "job_id": summary.get("job_id") or payload.get("job_id"),
        "request_id": summary.get("request_id") or payload.get("request_id"),
    }


def _cron_command_target_missing(command: str) -> bool:
    module_names = re.findall(r"-m\s+([A-Za-z0-9_\.]+)", command or "")
    for module_name in module_names:
        try:
            available = find_spec(module_name) is not None
        except (ImportError, ModuleNotFoundError, ValueError):
            available = False
        if not available:
            return True
    return False
