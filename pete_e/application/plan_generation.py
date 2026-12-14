"""Application service responsible for generating training plans."""

from __future__ import annotations

import datetime as dt
from contextlib import nullcontext
from typing import Callable

import psycopg

from pete_e.domain.workout_switch import require_programming
from pete_e.application.services import PlanService
from pete_e.infrastructure import log_utils
from pete_e.infrastructure.postgres_dal import PostgresDal


class PlanGenerationService:
    """Coordinates plan creation locally."""

    def __init__(
        self,
        dal_factory: Callable[[], PostgresDal] | None = None,
    ) -> None:
        self._dal_factory = dal_factory or PostgresDal
        """Initialize this object."""

    def run(self, start_date: dt.date, dry_run: bool = False) -> int:
        """Create a 5/3/1 block starting at ``start_date``."""
        require_programming()
        dal = self._dal_factory()
        try:
            plan_service = PlanService(dal)
            holder = getattr(dal, "hold_plan_generation_lock", None)
            lock_context = holder() if callable(holder) else nullcontext()

            with lock_context:
                from pete_e.domain.command_target import current_target
                if current_target() is not None:
                    from pete_e.application.composition import provide_strength_programme_episode_service
                    episodes = provide_strength_programme_episode_service(dal=dal, plan_service=plan_service)
                    episodes.ensure_legacy_generation_allowed(generation_date=start_date)
                plan_id = plan_service.create_next_plan_for_cycle(start_date=start_date)
                log_utils.info(f"Successfully created plan_id: {plan_id}")
                return plan_id
        except psycopg.Error as exc:
            log_utils.error(f"Plan generation failed: {exc}", exc_info=True)
            raise
        finally:
            dal.close()
