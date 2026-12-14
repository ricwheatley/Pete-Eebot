"""Independent local review of one exact capture. No runtime approval issuer."""

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, localcontext
from uuid import UUID

from pete_e.domain.jefit_import import bounds
from pete_e.domain.workout_evidence import (
    CompletedWorkout,
    HistoryProof,
    HistoryWindow,
    ObservedHistory,
    ObservedSet,
    WorkoutEvidence,
)


@dataclass(frozen=True)
class SaveReview:
    window: HistoryWindow
    connection_id: UUID
    account_id: str
    capture: UUID
    saved_pairs: frozenset[tuple[int, int]]
    operator_approved: bool = False
    identity_and_scope_verified: bool = False
    current_trees_verified: bool = False
    fresh_complete_window_verified: bool = False
    individual_pounds_verified: bool = False


def _sets(row):
    for log in row["logs"]:
        kind = log["record_type"]
        if (
            kind not in {"weight_and_reps", "reps"}
            or log.get("unit_system") != "metric"
        ):
            raise ValueError("Unsupported measurement")
        for item in log["log_sets"]:
            pounds = item.get("weight")
            kg = None
            if kind == "weight_and_reps" and pounds is not None:
                value = Decimal(pounds)
                with localcontext() as ctx:
                    ctx.prec = max(ctx.prec, len(value.as_tuple().digits) + 8)
                    kg = ObservedSet.kilograms(value)
            yield ObservedSet(
                log["exercise_id"],
                kind,
                item.get("reps"),
                kg,
                None,
                str(log["local_id"]),
                str(item["local_id"]),
                item["type"],
            )


def reviewed_history(binding, window, review, capture, coverage, issues, rows):
    """All-or-nothing. The operator must confirm each exact saved revision."""
    withheld = ObservedHistory(window)
    if (
        not isinstance(review, SaveReview)
        or review.window != window
        or window.profile_id != binding.profile_id
        or window.timezone != binding.timezone_name
        or binding.provider != "jefit"
        or not binding.connected
        or review.connection_id != binding.id
        or review.account_id != binding.account_id
        or review.capture != capture
        or not all(
            flag is True
            for flag in (
                review.operator_approved,
                review.identity_and_scope_verified,
                review.current_trees_verified,
                review.fresh_complete_window_verified,
                review.individual_pounds_verified,
            )
        )
        or coverage != "partial"
        or not rows
        or "data_only_unverified" not in issues
        or set(issues)
        - {
            "data_only_unverified",
            "hidden_logs_possible",
            "cache_unverified",
            "revision_uncertain",
        }
    ):
        return withheld
    lower, upper = bounds(window.start, window.cutoff, window.timezone)
    sessions = []
    pairs = set()
    for row, omissions in rows:
        pair = row["id"], row["local_id"]
        if (
            pair in pairs
            or pair not in review.saved_pairs
            or str(row["user_id"]) != binding.account_id
            or row.get("unit_system") != "metric"
            or set(omissions) - {"missing_metric", "set_type"}
            or not lower <= row["date"] < upper
        ):
            return withheld
        pairs.add(pair)
        try:
            sets = tuple(_sets(row))
        except (ValueError, ArithmeticError):
            return withheld
        sessions.append(
            CompletedWorkout(
                window.profile_id,
                binding.id,
                capture,
                f"{pair[0]}/{pair[1]}",
                datetime.fromtimestamp(row["date"], timezone.utc),
                sets,
            )
        )
    if review.saved_pairs != pairs:
        return withheld
    return ObservedHistory(
        window,
        WorkoutEvidence(
            window.profile_id, binding.id, capture, "complete", (), tuple(sessions)
        ),
        HistoryProof(
            window,
            binding.id,
            capture,
            frozenset(w.session_ref for w in sessions),
            True,
            True,
        ),
    )
