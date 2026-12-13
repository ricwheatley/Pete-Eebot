"""Repair one wger routine from an existing, immutable stored plan week."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Callable, Protocol, cast

from pete_e.domain.workout_switch import require_programming
from pete_e.application.exceptions import ConflictError, NotFoundError, ValidationError
from pete_e.application.services import WgerExportService
from pete_e.infrastructure.postgres_dal import PostgresDal
from pete_e.infrastructure.wger_client import WgerClient


class StoredPlanWeekReader(Protocol):
    """Read/export operations available to the guarded replacement workflow."""

    def get_plan_week_reference(self, week_start: date) -> dict[str, Any] | None: ...

    def get_plan_week_reference_for_profile(
        self,
        profile_id: int,
        week_start: date,
    ) -> dict[str, Any] | None: ...

    def get_plan_week_rows(self, plan_id: int, week_number: int) -> list[dict[str, Any]]: ...

    def get_plan_decision_trace(self, plan_id: int, week_number: int) -> list[dict[str, Any]]: ...

    def get_plan_owner(self, plan_id: int) -> dict[str, Any] | None: ...


@dataclass(frozen=True)
class WgerWeekReplacementResult:
    """Outcome of replacing one wger week from stored plan rows."""

    plan_id: int
    week_number: int
    week_start: date
    routine_id: int
    deleted_existing: bool
    days_sent: int
    success: bool = True

    def summary_line(self) -> str:
        action = "Deleted the existing wger week and resent" if self.deleted_existing else "No wger week was present; sent"
        return (
            f"{action} {self.days_sent} day(s) from stored plan {self.plan_id}, "
            f"week {self.week_number} ({self.week_start.isoformat()})."
        )


class WgerWeekReplacementService:
    """Replace only the external wger week; never generate or update a plan."""

    def __init__(
        self,
        *,
        dal: StoredPlanWeekReader,
        wger_client: WgerClient | None = None,
        export_service: WgerExportService | None = None,
        profile_id: int | None = None,
    ) -> None:
        self._dal = dal
        self._export_service = export_service or WgerExportService(
            dal=cast(PostgresDal, dal),
            wger_client=wger_client,
        )
        if profile_id is not None and (
            not isinstance(profile_id, int)
            or isinstance(profile_id, bool)
            or profile_id < 1
        ):
            raise ValueError("profile_id must be a positive persisted profile ID")
        self._profile_id = profile_id

    def replace_week(self, week_start: date) -> WgerWeekReplacementResult:
        """Verify or replace the exact stored week through its owned export intent."""

        require_programming(self._dal, self._profile_id)
        if not isinstance(week_start, date) or week_start.weekday() != 0:
            raise ValidationError(
                "week_start must be a Monday so the stored plan week can be matched exactly.",
                code="invalid_week_start",
            )

        if self._profile_id is None:
            reference = self._dal.get_plan_week_reference(week_start)
        else:
            reader = getattr(
                self._dal,
                "get_plan_week_reference_for_profile",
                None,
            )
            if not callable(reader):
                raise ConflictError(
                    "Profile-aware stored-plan selection is unavailable; nothing "
                    "was changed in wger.",
                    code="profile_plan_reader_unavailable",
                )
            reference = reader(self._profile_id, week_start)
        if not reference:
            raise NotFoundError(
                f"No stored plan week starts on {week_start.isoformat()}; nothing was changed in wger.",
                code="stored_plan_week_not_found",
            )

        resolved_week_start = self._coerce_date(reference.get("week_start"))
        if resolved_week_start != week_start:
            raise ConflictError(
                "The stored plan lookup did not return the exact requested week; nothing was changed in wger.",
                code="stored_plan_week_mismatch",
            )

        try:
            plan_id = int(reference["plan_id"])
            week_number = int(reference["week_number"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ConflictError(
                "The stored plan week reference is incomplete; nothing was changed in wger.",
                code="invalid_stored_plan_week",
            ) from exc
        if plan_id < 1 or week_number < 1:
            raise ConflictError(
                "The stored plan week reference is invalid; nothing was changed in wger.",
                code="invalid_stored_plan_week",
            )

        if self._profile_id is not None:
            owner = self._dal.get_plan_owner(plan_id)
            if not owner or owner.get('profile_id') != self._profile_id:
                raise ConflictError(
                    'The stored plan does not belong to the selected profile; nothing was changed in wger.',
                    code='stored_plan_owner_mismatch',
                )

        export = self._export_service.replace_stored_plan_week(
            plan_id=plan_id,
            week_number=week_number,
            start_date=week_start,
        )
        return WgerWeekReplacementResult(
            plan_id=plan_id,
            week_number=week_number,
            week_start=week_start,
            routine_id=int(export["routine_id"]),
            deleted_existing=bool(export["deleted_existing"]),
            days_sent=int(export["days"]),
        )

    @staticmethod
    def _coerce_date(value: Any) -> date | None:
        if isinstance(value, date):
            return value
        if isinstance(value, str):
            try:
                return date.fromisoformat(value)
            except ValueError:
                return None
        return None


def run_wger_week_replacement(
    *,
    week_start: date,
    dal_factory: Callable[[], PostgresDal] | None = None,
    wger_client_factory: Callable[[], WgerClient] | None = None,
    profile_id: int | None = None,
) -> WgerWeekReplacementResult:
    """Composition boundary used by the web operation."""

    require_programming()
    dal = (dal_factory or PostgresDal)()
    try:
        require_programming(dal, profile_id)
        service = WgerWeekReplacementService(
            dal=dal,
            wger_client=wger_client_factory() if wger_client_factory else None,
            profile_id=profile_id,
        )
        return service.replace_week(week_start)
    finally:
        close = getattr(dal, "close", None)
        if callable(close):
            close()


__all__ = [
    "WgerWeekReplacementResult",
    "WgerWeekReplacementService",
    "run_wger_week_replacement",
]
