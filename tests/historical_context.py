"""Compose the real snapshot reader for historical evidence tests only."""

from pete_e.application.composition import (
    provide_running_goal_repository,
    provide_running_goal_resolver,
)
from pete_e.application.plan_generation_context import (
    LegacyPlanGenerationContextAssembler,
)
from pete_e.config import settings
from pete_e.infrastructure import log_utils
from pete_e.infrastructure.profile_repository import PostgresProfileRepository


def historical_context_reader(*, dal):
    return LegacyPlanGenerationContextAssembler(
        data_source=dal,
        settings_source=settings,
        profile_source=PostgresProfileRepository(pool=dal.pool),
        running_goal_resolver=provide_running_goal_resolver(
            repository=provide_running_goal_repository(dal=dal)
        ),
        warning_sink=log_utils.warn,
    )
