"""Domain contracts for importing performed workout sets from wger."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, Mapping, Protocol, Sequence
from uuid import UUID

from pete_e.domain.provider_connection import ProviderConnection


@dataclass(frozen=True)
class WgerWorkoutSet:
    """One normalized performed set from the wger workout log."""

    source_id: str
    session_id: str | None
    performed_at: datetime
    day: date
    exercise_id: int
    set_number: int
    reps: int | None
    weight_kg: Decimal | None
    rir: float | None
    duration_seconds: Decimal | None = None
    performance: Mapping[str, str] | None = None


class WgerOutcomeOmissionReason(StrEnum):
    RULE_MISMATCH = "rule_mismatch"
    TIME_UNSUPPORTED = "time_unsupported"
    DISTANCE_UNSUPPORTED = "distance_unsupported"
    REPETITIONS_MISSING = "repetitions_missing"
    REPETITIONS_NONPOSITIVE = "repetitions_nonpositive"
    OUTSIDE_WINDOW = "outside_window"


@dataclass(frozen=True)
class WgerWorkoutOmission:
    """An unrepresented provider row, not a zero-valued performed set.

    Identity is still installation scoped and is not owner authority.
    The bound importer persists these alongside its raw response and window.
    No duration, target, side or owner is reconstructed here.
    """

    source_id: str
    exercise_id: int
    performed_at: datetime
    day: date
    reason: WgerOutcomeOmissionReason
    session_id: str | None = None

    @property
    def status(self) -> str:
        if self.reason == WgerOutcomeOmissionReason.OUTSIDE_WINDOW:
            return "excluded"
        if self.reason in {
            WgerOutcomeOmissionReason.RULE_MISMATCH,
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
    connection_id: UUID | None = None
    import_id: UUID | None = None
    timed: int = 0

    @property
    def repetition_evidence_status(self) -> str:
        """Coverage of this response's repetition lane, never all training.

        Old summaries containing only skip counts cannot prove completeness.
        Empty denotes no accepted repetition rows in a fully represented window;
        it does not assert no activity, ownership or duration/side coverage.
        """
        if self.skipped != len(self.omissions):
            return "unavailable"
        if self.timed:
            return "partial" if self.accepted > self.timed else "unsupported"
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

    def get_exercise_performance_metadata(
        self, exercise_ids: Sequence[int]
    ) -> Mapping[int, Any]: ...

    def validate_wger_exercise_ids(self, exercise_ids: Sequence[int]) -> None:
        """Raise when any remote exercise is absent from the local catalogue."""

    def reconcile_wger_logs(
        self,
        *,
        start_date: date,
        end_date: date,
        workout_sets: Sequence[WgerWorkoutSet],
        binding: ProviderConnection,
        import_id: UUID,
        omissions: Sequence[WgerWorkoutOmission],
        raw_logs: Sequence[Mapping[str, Any]],
        exercise_uuids: Mapping[int, UUID],
    ) -> int:
        """Atomically replace the supplied inclusive source window."""

    def record_wger_import_failure(
        self, *, binding: ProviderConnection, start_date: date, end_date: date
    ) -> None:
        """Retain unavailable coverage without deleting the last observations."""


@dataclass(frozen=True)
class WgerLiftEvidence:
    """Source-selected history and durable coverage, held under a source lease.

    IDs and these diagnostic values do not grant authority. Persistence rechecks
    the source, plan and exact current input rows before accepting results.
    """

    binding: ProviderConnection
    start_date: date
    end_date: date
    exercise_ids: tuple[int, ...]
    rows: tuple[Mapping[str, Any], ...]
    days: tuple[Mapping[str, Any], ...]

    @property
    def status(self) -> str:
        """Repetition coverage only. Timed observations remain independently readable."""
        if len(self.days) != (self.end_date - self.start_date).days + 1 or any(
            not day["complete"] or day["invalidated"] for day in self.days
        ):
            return "unavailable"
        if any(not row.get("catalog_matches", True) for row in self.rows):
            return "unavailable"
        omitted = [row for row in self.rows if row.get("omission_reason")]
        accepted = [row for row in self.rows if not row.get("omission_reason")]
        if any(row.get("duration_seconds") is not None for row in accepted):
            return (
                "partial"
                if any(row.get("reps") for row in accepted) or omitted
                else "unsupported"
            )
        if omitted:
            if accepted:
                return "partial"
            return (
                "unsupported"
                if all(
                    row["omission_reason"]
                    in {"time_unsupported", "distance_unsupported", "rule_mismatch"}
                    for row in omitted
                )
                else "unavailable"
            )
        return "available" if accepted else "empty"

    def lift_history(self) -> dict[str, list[dict[str, Any]]]:
        if self.status not in {"available", "empty"}:
            raise ValueError(f"Scoped repetition evidence is {self.status}")
        result: dict[str, list[dict[str, Any]]] = {}
        for row in self.rows:
            rule = row.get("performance")
            if rule and (
                rule["kind"] != "weighted_repetitions"
                or rule["laterality"] != "bilateral"
            ):
                raise ValueError("Performance rule incompatible with lift history")
            result.setdefault(str(row["exercise_id"]), []).append(dict(row))
        return result


__all__ = [
    "WgerLiftEvidence",
    "WgerWorkoutImportSummary",
    "WgerWorkoutIngestResult",
    "WgerWorkoutIngestor",
    "WgerWorkoutRepository",
    "WgerWorkoutSet",
    "WgerWorkoutOmission",
    "WgerOutcomeOmissionReason",
]
