"""Domain contracts for importing performed workout sets from wger."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Mapping, Protocol, Sequence


@dataclass(frozen=True)
class WgerWorkoutSet:
    """One normalized performed set from the wger workout log."""

    source_id: str
    session_id: str | None
    performed_at: datetime
    day: date
    exercise_id: int
    set_number: int
    reps: int
    weight_kg: Decimal | None
    rir: float | None


class WgerOutcomeOmissionReason(StrEnum):
    TIME_UNSUPPORTED = "time_unsupported"
    DISTANCE_UNSUPPORTED = "distance_unsupported"
    REPETITIONS_MISSING = "repetitions_missing"
    REPETITIONS_NONPOSITIVE = "repetitions_nonpositive"
    OUTSIDE_WINDOW = "outside_window"


@dataclass(frozen=True)
class WgerWorkoutOmission:
    """An unrepresented provider row, not a zero-valued performed set.

    Identity is still installation scoped and is not owner authority. These
    diagnostics are transient until 14 persists source-owned evidence. No raw
    duration, target, side or owner is reconstructed here.
    """

    source_id: str
    exercise_id: int
    performed_at: datetime
    day: date
    reason: WgerOutcomeOmissionReason

    @property
    def status(self) -> str:
        if self.reason == WgerOutcomeOmissionReason.OUTSIDE_WINDOW:
            return "excluded"
        if self.reason in {
            WgerOutcomeOmissionReason.TIME_UNSUPPORTED,
            WgerOutcomeOmissionReason.DISTANCE_UNSUPPORTED,
        }:
            return "unsupported"
        return "unavailable"


@dataclass(frozen=True)
class WgerWorkoutImportSummary:
    """Counts and date bounds for one bounded wger reconciliation."""

    start_date: date
    end_date: date
    fetched: int
    accepted: int
    skipped: int
    stored: int
    dry_run: bool = False
    omissions: tuple[WgerWorkoutOmission, ...] = ()

    @property
    def repetition_evidence_status(self) -> str:
        """Coverage of this response's repetition lane, never all training.

        Old summaries containing only skip counts cannot prove completeness.
        Empty denotes no accepted repetition rows in a fully represented window;
        it does not assert no activity, ownership or duration/side coverage.
        """
        if self.skipped != len(self.omissions):
            return "unavailable"
        if any(
            self.start_date <= omission.day <= self.end_date
            and omission.status != "excluded"
            for omission in self.omissions
        ):
            return "partial" if self.accepted else "unavailable"
        return "available" if self.accepted else "empty"


@dataclass(frozen=True)
class WgerWorkoutIngestResult:
    """Outcome of importing a complete wger workout-log window."""

    success: bool
    summary: WgerWorkoutImportSummary | None = None
    failures: Sequence[str] = field(default_factory=tuple)
    statuses: Mapping[str, str] = field(default_factory=dict)
    alerts: Sequence[str] = field(default_factory=tuple)
    error: str | None = None

    @property
    def repetition_evidence_status(self) -> str:
        if not self.success or self.summary is None:
            return "unavailable"
        return self.summary.repetition_evidence_status

    def summary_line(self) -> str:
        """Return a compact operator-facing result line."""

        if self.summary is None:
            return f"Wger sync failed: {self.error or 'unknown error'}"
        summary = self.summary
        mode = "dry-run" if summary.dry_run else "reconciled"
        outcome = "success" if self.success else "failed"
        return (
            f"Wger sync {mode}: {summary.start_date.isoformat()} to "
            f"{summary.end_date.isoformat()} | result={outcome} | fetched={summary.fetched} | "
            f"accepted={summary.accepted} | skipped={summary.skipped} | "
            f"stored={summary.stored}"
        )


class WgerWorkoutIngestor(Protocol):
    """Contract for reconciling a bounded wger workout-log window."""

    def ingest(
        self,
        *,
        start_date: date,
        end_date: date,
        dry_run: bool = False,
    ) -> WgerWorkoutIngestResult:
        """Fetch, validate, and optionally persist the inclusive date range."""


class WgerWorkoutRepository(Protocol):
    """Persistence operations needed by the wger workout ingestor."""

    def validate_wger_exercise_ids(self, exercise_ids: Sequence[int]) -> None:
        """Raise when any remote exercise is absent from the local catalogue."""

    def reconcile_wger_logs(
        self,
        *,
        start_date: date,
        end_date: date,
        workout_sets: Sequence[WgerWorkoutSet],
    ) -> int:
        """Atomically replace the supplied inclusive source window."""


__all__ = [
    "WgerWorkoutImportSummary",
    "WgerWorkoutIngestResult",
    "WgerWorkoutIngestor",
    "WgerWorkoutRepository",
    "WgerWorkoutSet",
    "WgerWorkoutOmission",
    "WgerOutcomeOmissionReason",
]
