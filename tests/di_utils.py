from __future__ import annotations

from typing import Any, Dict, Mapping, Type

from pete_e.application.services import PlanService
from pete_e.application.collaborator_contracts import CycleContract, ValidationContract
from pete_e.domain.daily_sync import DailySyncResult, DailySyncService
from pete_e.domain.cycle_service import CycleService
from pete_e.application.validation_service import ValidationService
from pete_e.infrastructure.di_container import build_container
from pete_e.infrastructure.postgres_dal import PostgresDal

ServiceType = Type[Any]


def build_stub_container(
    *,
    dal: Any | None = None,
    plan_service: Any | None = None,
    daily_sync_service: Any | None = None,
    extra_overrides: Mapping[ServiceType, Any] | None = None,
):
    """Construct a container seeded with stubbed dependencies for tests."""
    overrides: Dict[ServiceType, Any] = {}
    if dal is not None:
        overrides[PostgresDal] = dal
    if plan_service is not None:
        overrides[PlanService] = plan_service
    if daily_sync_service is not None:
        overrides[DailySyncService] = daily_sync_service
    else:
        overrides[DailySyncService] = _NoopDailySyncService()
    if extra_overrides:
        overrides.update(extra_overrides)
    return build_container(overrides=overrides or None)


class _NoopDailySyncService:
    def __init__(self) -> None:
        self.full_calls: list[int] = []
        self.withings_calls: list[int] = []
        """Initialize this object."""

    def run_full(self, *, days: int) -> DailySyncResult:
        self.full_calls.append(days)
        return DailySyncResult(success=True, failures=(), statuses={}, alerts=())
        """Perform run full."""

    def run_withings_only(self, *, days: int) -> DailySyncResult:
        self.withings_calls.append(days)
        return DailySyncResult(success=True, failures=(), statuses={}, alerts=())
        """Perform run withings only."""

    """Represent NoopDailySyncService."""


__all__ = ["build_stub_container", "build_contract_container"]


def build_contract_container(
    *,
    dal: Any | None = None,
    validation_service: ValidationContract | None = None,
    cycle_service: CycleContract | None = None,
    extra_overrides: Mapping[ServiceType, Any] | None = None,
):
    """Build a test container with contract-level overrides for fast unit tests."""
    overrides: Dict[ServiceType, Any] = {
        ValidationService: validation_service or ValidationService(dal or object()),
        CycleService: cycle_service or CycleService(),
    }
    if dal is not None:
        overrides[PostgresDal] = dal
    if extra_overrides:
        overrides.update(extra_overrides)
    return build_container(overrides=overrides)
