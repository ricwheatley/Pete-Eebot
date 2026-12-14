"""Offline v1 audit projection. No completion, conversion or coverage proof."""

import json
import re
from collections import Counter
from decimal import Decimal

SESSION = set(
    "id local_id user_id date edit_time numeric_day_id total_time workout_time rest_time wasted_time exercise_count total_weight records_broken calories avg_heart_rate exertion".split()
)
LOG = set(
    "local_id session_id local_session_id date edit_time day_item_id superset cardio_local_id autoplay_generated record".split()
)
METRICS = {
    "weight_and_reps": {"weight", "reps", "interval"},
    "reps": {"reps", "interval"},
    "duration": {"duration"},
    "reps_and_duration": {"duration", "reps"},
    "cardio": {"duration", "calories", "distance", "speed", "laps"},
}
VALUES = set.union(*METRICS.values())
SET = {"local_id", "exercise_log_id", "index", "date", "edit_time"} | VALUES
LABELS = {"unit_system", "type", "record_type", "mode"}
REFERENCES = {"day_id", "day_exercise_id", "exercise_id"}


def _positive(value):
    return type(value) is int and 0 < value < 2**63


def _audit(row, fields, issues, *, owner=None):
    if not isinstance(row, dict):
        raise ValueError("Invalid observation")
    result = {}
    for key, value in row.items():
        if key == "user_id" and fields is not SESSION:
            # Some list responses repeat the session owner on logs and sets.
            # Verify each independently, keeping one canonical audit owner.
            if not _positive(value) or value != owner:
                raise ValueError("Invalid child owner")
            continue
        if key in fields:
            if value is not None and type(value) not in (int, float, Decimal):
                raise ValueError("Invalid numeric evidence")
            if isinstance(value, Decimal):
                if not value.is_finite():
                    raise ValueError("Invalid decimal evidence")
                value = str(value)
        elif key in REFERENCES:
            if value is not None and not re.fullmatch(r"[du]_[0-9]+", str(value)):
                raise ValueError("Invalid exercise or day reference")
        elif key in LABELS:
            if value is not None and not re.fullmatch(r"[a-z_-]{1,40}", str(value)):
                raise ValueError("Invalid evidence label")
        elif key == "is_system_exercise" and type(value) is bool:
            pass
        else:
            issues.add("unsupported_field")
            continue
        result[key] = value
    if not _positive(row.get("date")):
        issues.add("missing_timestamp")
    return result


def _children(row, name, issues):
    children = row.pop(name, None)
    if not children:
        issues.add("missing_" + name)
    if children is None:
        return []
    if not isinstance(children, list):
        raise ValueError("Invalid collection")
    seen = set()
    identities = set()
    unique = []
    for child in children:
        if not isinstance(child, dict) or not _positive(child.get("local_id")):
            raise ValueError("Invalid child identity")
        key = child["local_id"]
        signature = json.dumps(child, sort_keys=True, allow_nan=False, default=str)
        if signature in seen:
            continue
        seen.add(signature)
        if key in identities:
            issues.add("conflicting_" + name)
        identities.add(key)
        unique.append(child)
    return unique


def _log(raw, session, issues):
    row = raw.copy()
    # Expanded reads can include catalogue metadata. Keep only the verified
    # reference and never ingest names or other display text as evidence.
    if "exercise" in row:
        detail = row.pop("exercise")
        if not isinstance(detail, dict) or detail.get("id") != row.get("exercise_id"):
            issues.add("identity_conflict")
    sets = _children(row, "log_sets", issues)
    result = _audit(row, LOG, issues, owner=session["user_id"])
    if any(
        not _positive(row.get(field)) or row[field] != session[parent]
        for field, parent in (("session_id", "id"), ("local_session_id", "local_id"))
    ):
        issues.add("session_parent")
    if not row.get("exercise_id"):
        issues.add("exercise_missing")
    if row.get("unit_system") and session.get("unit_system") != row["unit_system"]:
        issues.add("unit_conflict")
    metrics = METRICS.get(row.get("record_type"))
    for item in sets:
        if (
            not _positive(item.get("exercise_log_id"))
            or item["exercise_log_id"] != row["local_id"]
        ):
            issues.add("set_parent")
        if type(item.get("index")) is not int or item["index"] < 0:
            issues.add("set_index")
        if item.get("unit_system") and item["unit_system"] != row.get(
            "unit_system", session.get("unit_system")
        ):
            issues.add("unit_conflict")
        if item.get("type") not in ("default", "drop", "failure", "warm-up"):
            issues.add("set_type")
        if not metrics or (item.keys() & VALUES) - metrics:
            issues.add("unsupported_metric")
        elif any(item.get(key) is None for key in metrics - {"interval"}):
            issues.add("missing_metric")
        if any(
            isinstance(item.get(key), (int, float, Decimal)) and item[key] < 0
            for key in VALUES
        ):
            issues.add("negative_metric")
    if "log_sets" in raw:
        result["log_sets"] = (
            None
            if raw["log_sets"] is None
            else [_audit(item, SET, issues, owner=session["user_id"]) for item in sets]
        )
    return result


def observations(sessions, account_id):
    """Return detached JSON and omission codes, never an admitted workout."""
    if not isinstance(sessions, list):
        raise ValueError("Expected session list")
    unique = {}
    for session in sessions:
        if (
            not isinstance(session, dict)
            or not all(_positive(session.get(k)) for k in ("id", "local_id", "user_id"))
            or str(session["user_id"]) != account_id
        ):
            raise ValueError("Invalid session identity")
        key = json.dumps(session, sort_keys=True, allow_nan=False, default=str)
        unique[key] = session
    pairs = Counter((s["id"], s["local_id"]) for s in unique.values())
    result = []
    for session in unique.values():
        issues = set()
        if pairs[session["id"], session["local_id"]] > 1:
            issues.add("conflicting_session")
        row = session.copy()
        logs = _children(row, "logs", issues)
        facts = _audit(row, SESSION, issues)
        if not _positive(row.get("edit_time")):
            issues.add("missing_edit_time")
        if row.get("exercise_count") != len(logs):
            issues.add("count_mismatch")
        if "logs" in session:
            facts["logs"] = (
                None
                if session["logs"] is None
                else [_log(log, session, issues) for log in logs]
            )
        result.append((facts, sorted(issues)))
    return result
