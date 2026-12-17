"""Interface-style contracts for orchestrator collaborators."""

from __future__ import annotations

from datetime import date
from typing import Any, Dict, Iterable, Protocol, Sequence, Tuple

from pete_e.application.validation_service import ValidationService


class DataAccessContract(Protocol):
    def close(self) -> None: ...

    def get_active_plan(self) -> Dict[str, Any] | None: ...

    def get_metrics_overview(self, target: date) -> Tuple[Sequence[str], Iterable[Sequence[Any]]]: ...

    def get_plan_for_day(self, target: date) -> Tuple[Sequence[str], Iterable[Sequence[Any]]]: ...

    def get_historical_data(self, start_date: date, end_date: date) -> Iterable[Any]: ...

    def get_recent_running_workouts(self, *, days: int, end_date: date) -> Iterable[Any]: ...

    def get_recent_running_workouts_for_profile(
        self,
        profile_id: int | None,
        *,
        days: int,
        end_date: date,
    ) -> Iterable[Any]: ...


class SyncContract(Protocol):
    def run_full(self, *, days: int) -> Any: ...

    def run_withings_only(self, *, days: int) -> Any: ...


class MessagingContract(Protocol):
    def send_message(self, message: str) -> bool: ...


class ValidationContract(Protocol):
    def assess_plan(self, reference_date: date) -> Any: ...

    def apply_adjustment(self, decision: Any, **kwargs: Any) -> Any: ...

    def validate_and_adjust_plan(self, reference_date: date) -> Any: ...


__all__ = [
    "DataAccessContract",
    "MessagingContract",
    "SyncContract",
    "ValidationContract",
    "ValidationService",
]
