"""Send validated training plans to the Wger API."""

from datetime import date
import hashlib
import json
from typing import Any, Dict, List, Optional

from pete_e.domain.data_access import DataAccessLayer
from pete_e.application.services import WgerExportService
from pete_e.infrastructure import log_utils

def _summarize_adherence(adherence_snapshot: Optional[Dict[str, Any]]) -> str:
    if not adherence_snapshot:
        return ""

    try:
        ratio = float(adherence_snapshot.get("ratio", 0.0))
        actual_total = float(adherence_snapshot.get("actual_total", 0.0))
        planned_total = float(adherence_snapshot.get("planned_total", 0.0))
    except (TypeError, ValueError):
        return ""

    return (
        f" Adherence ratio {ratio:.2f} "
        f"(actual {actual_total:.1f}kg vs planned {planned_total:.1f}kg)."
    )
    """Perform summarize adherence."""

def _payload_checksum(payload: Dict[str, Any]) -> str:
    body = json.dumps(payload, sort_keys=True)
    return hashlib.sha1(body.encode("utf-8")).hexdigest()
    """Perform payload checksum."""

def _normalise_weight(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
    """Perform normalise weight."""


def _flatten_week_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    plan_id = payload.get("plan_id")
    week_number = payload.get("week_number")
    sets: List[Dict[str, Any]] = []
    order = 1
    for day in payload.get("days", []):
        dow = int(day.get("day_of_week", 0) or 0)
        exercises = day.get("exercises", [])
        for exercise in exercises:
            entry = {
                "day_of_week": dow,
                "exercise_base": exercise.get("exercise"),
                "sets": exercise.get("sets"),
                "reps": exercise.get("reps"),
                "weight": _normalise_weight(exercise.get("target_weight_kg")),
                **{key:exercise[key] for key in ("duration_seconds","side","units","rest_seconds") if key in exercise},
                "order": order,
                "comment": (exercise.get("comment") or "").strip(),
            }
            sets.append(entry)
            order += 1
    return {
        "plan_id": plan_id,
        "week_number": week_number,
        "sets": sets,
    }
    """Perform flatten week payload."""


def _summarize_adherence(adherence_snapshot: Optional[Dict[str, Any]]) -> str:
    if not adherence_snapshot:
        return ""

    try:
        ratio = float(adherence_snapshot.get("ratio", 0.0))
        actual_total = float(adherence_snapshot.get("actual_total", 0.0))
        planned_total = float(adherence_snapshot.get("planned_total", 0.0))
    except (TypeError, ValueError):
        return ""

    return (
        f" Adherence ratio {ratio:.2f} "
        f"(actual {actual_total:.1f}kg vs planned {planned_total:.1f}kg)."
    )
    """Perform summarize adherence."""


def push_week(
    dal: DataAccessLayer,
    plan_id: int,
    week: int = 1,
    *,
    start_date: date,
) -> Dict[str, Any]:
    """Push a single plan week to Wger with idempotency guards."""

    export_service = WgerExportService(dal)

    try:
        # Use the service to perform the export
        result = export_service.export_plan_week(
            plan_id=plan_id,
            week_number=week,
            start_date=start_date,
            force_overwrite=True,
        )

        if result.get("status") == "skipped":
            log_utils.log_message(
                f"Wger export already exists for plan {plan_id} week {week}; skipping push.",
                "INFO",
            )
        else:
            log_utils.log_message(
                f"[wger_export] Sent plan {plan_id} week {week} to Wger. Response: {result}",
                "INFO",
            )

        return result

    except Exception as exc:
        log_utils.log_message(
            f"[ERROR] [WGER] Export failed for plan {plan_id} week {week}: {exc}",
            "ERROR",
        )
        raise
