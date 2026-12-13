"""Application dependency composition roots and provider helpers."""
from __future__ import annotations

from typing import TYPE_CHECKING, Callable, cast

from pete_e.application.adapter_contracts import NotificationChannel
from pete_e.application.coach_voice import CoachVoiceService
from pete_e.application.daily_summary import DailySummaryMessageBuilder
from pete_e.application.message_preview import (
    MessagePreviewService,
    TrainerMessageBuilder,
)
from pete_e.application.morning_report import MorningReportOperation
from pete_e.application.plan_generation_context import (
    LegacyPlanGenerationContextAssembler,
    PlanGenerationContextAssembler,
)
from pete_e.application.profile_service import ProfileService
from pete_e.application.running_goal import RunningGoalRepository, RunningGoalResolver
from pete_e.application.services import PlanService, WgerExportService
from pete_e.application.strength_programme import StrengthProgrammeEpisodeService
from pete_e.application.user_service import UserService
from pete_e.application.validation_service import ValidationService
from pete_e.application.weekly_plan_message import (
    WeeklyPlanCoachStateProvider,
    WeeklyPlanMessageBuilder,
    WeeklyPlanPresentationService,
    WeeklyPlanRenderer,
    select_legacy_weekly_plan_reader,
    select_legacy_weekly_plan_voice,
)
from pete_e.config import settings
from pete_e.domain.cycle_service import CycleService
from pete_e.domain.daily_sync import AppleHealthIngestor, DailySyncService
from pete_e.domain.narrative_builder import NarrativeBuilder
from pete_e.domain.wger_workouts import WgerWorkoutIngestor
from pete_e.infrastructure import log_utils
from pete_e.infrastructure.apple_dropbox_client import AppleDropboxClient
from pete_e.infrastructure.apple_health_ingestor import AppleHealthDropboxIngestor
from pete_e.infrastructure.ollama_client import OllamaChatClient
from pete_e.infrastructure.postgres_dal import PostgresDal
from pete_e.infrastructure.profile_repository import PostgresProfileRepository
from pete_e.infrastructure.running_goal_repository import PostgresRunningGoalRepository
from pete_e.infrastructure.strength_programme_repository import (
    PostgresStrengthProgrammeRepository,
)
from pete_e.infrastructure.telegram_client import TelegramClient
from pete_e.infrastructure.telegram_notification_channel import TelegramNotificationChannel
from pete_e.infrastructure.user_repository import PostgresUserRepository
from pete_e.infrastructure.wger_client import WgerClient
from pete_e.infrastructure.wger_workout_ingestor import WgerWorkoutLogIngestor
from pete_e.infrastructure.withings_client import WithingsClient

if TYPE_CHECKING:
    from pete_e.application.api_services import MetricsService


def provide_postgres_dal() -> PostgresDal:
    return PostgresDal()


def provide_wger_client(*, profile_id=None, connection_id=None, timeout=None) -> WgerClient:
    from pete_e.application.provider_connections import bound_client
    return bound_client("wger", profile_id=profile_id, connection_id=connection_id, timeout=timeout)


def provide_apple_dropbox_client(*, profile_id=None, connection_id=None, request_timeout=None) -> AppleDropboxClient:
    from pete_e.application.provider_connections import bound_client
    return bound_client("dropbox", profile_id=profile_id, connection_id=connection_id, timeout=request_timeout)


def provide_withings_client(*, profile_id=None, connection_id=None, request_timeout=None) -> WithingsClient:
    from pete_e.application.provider_connections import bound_client
    return bound_client("withings", profile_id=profile_id, connection_id=connection_id, timeout=request_timeout)


def provide_telegram_client() -> TelegramClient:
    return TelegramClient()


def provide_telegram_notification_channel(*, client: TelegramClient) -> NotificationChannel:
    return TelegramNotificationChannel(client=client)


def provide_morning_report_operation(
    *,
    summary_builder: DailySummaryMessageBuilder,
    telegram_client: TelegramClient,
) -> MorningReportOperation:
    """Compose the production summary builder and Telegram notification adapter."""

    return MorningReportOperation(
        summary_builder=summary_builder,
        notification_channel=provide_telegram_notification_channel(
            client=telegram_client
        ),
    )


def provide_message_preview_service(
    *,
    summary_builder: DailySummaryMessageBuilder,
    trainer_builder: TrainerMessageBuilder,
    weekly_builder: WeeklyPlanMessageBuilder,
) -> MessagePreviewService:
    """Compose the three established application message builders."""

    return MessagePreviewService(
        summary_builder=summary_builder,
        trainer_builder=trainer_builder,
        weekly_builder=weekly_builder,
    )


def provide_apple_health_ingestor(
    *,
    dal: PostgresDal,
    client: AppleDropboxClient,
    profile_service: ProfileService | None = None,
) -> AppleHealthIngestor:
    return AppleHealthDropboxIngestor(
        dal=dal,
        client=client,
        profile_service=profile_service or provide_profile_service(dal=dal),
    )


def provide_plan_generation_context_assembler(
    *,
    dal: PostgresDal,
    running_goal_resolver: RunningGoalResolver | None = None,
) -> PlanGenerationContextAssembler:
    pool = getattr(dal, "pool", None)
    profile_repository = (
        PostgresProfileRepository(pool=pool) if pool is not None else None
    )
    return LegacyPlanGenerationContextAssembler(
        data_source=dal,
        settings_source=settings,
        profile_source=profile_repository,
        running_goal_resolver=(
            running_goal_resolver
            if running_goal_resolver is not None
            else provide_running_goal_resolver(
                repository=provide_running_goal_repository(dal=dal)
            )
        ),
        warning_sink=log_utils.warn,
    )


def provide_running_goal_repository(
    *,
    dal: PostgresDal,
) -> RunningGoalRepository | None:
    pool = getattr(dal, "pool", None)
    return PostgresRunningGoalRepository(pool=pool) if pool is not None else None


def provide_running_goal_resolver(
    *,
    repository: RunningGoalRepository | None = None,
) -> RunningGoalResolver:
    return RunningGoalResolver(settings_source=settings, repository=repository)


def provide_metrics_service(
    *,
    dal: PostgresDal,
    profile_service: ProfileService | None = None,
    running_goal_resolver: RunningGoalResolver | None = None,
) -> MetricsService:
    from pete_e.application.api_services import MetricsService

    pool = getattr(dal, "pool", None)
    if pool is None and profile_service is None and running_goal_resolver is None:
        return MetricsService(dal)
    resolved_profile_service = profile_service or ProfileService(
        PostgresProfileRepository(pool=pool) if pool is not None else None
    )
    return MetricsService(
        dal,
        profile_service=resolved_profile_service,
        running_goal_resolver=running_goal_resolver
        or provide_running_goal_resolver(
            repository=provide_running_goal_repository(dal=dal)
        ),
    )


def provide_plan_service(
    *,
    dal: PostgresDal,
    context_assembler: PlanGenerationContextAssembler | None = None,
) -> PlanService:
    return PlanService(
        dal,
        context_assembler=(
            context_assembler
            if context_assembler is not None
            else provide_plan_generation_context_assembler(dal=dal)
        ),
    )


def provide_strength_programme_episode_service(
    *,
    dal: PostgresDal,
    plan_service: PlanService,
    context_assembler: PlanGenerationContextAssembler | None = None,
) -> StrengthProgrammeEpisodeService:
    resolved_context = (
        context_assembler
        if context_assembler is not None
        else provide_plan_generation_context_assembler(dal=dal)
    )
    return StrengthProgrammeEpisodeService(
        repository=PostgresStrengthProgrammeRepository(pool=dal.pool),
        plan_service=plan_service,
        context_assembler=resolved_context,
        active_plan_source=dal,
    )


def provide_user_service(*, dal: PostgresDal) -> UserService:
    return UserService(PostgresUserRepository(pool=dal.pool))


def provide_profile_service(*, dal: object) -> ProfileService:
    pool = getattr(dal, "pool", None)
    return ProfileService(
        PostgresProfileRepository(pool=pool) if pool is not None else None
    )


def provide_wger_export_service(
    *,
    dal: PostgresDal,
    wger_client: WgerClient,
    validation_service: ValidationService | None = None,
) -> WgerExportService:
    return WgerExportService(
        dal=dal,
        validation_service=validation_service or provide_validation_service(dal=dal),
    )


def provide_wger_workout_ingestor(
    *,
    repository: PostgresDal,
    wger_client: WgerClient,
) -> WgerWorkoutIngestor:
    return WgerWorkoutLogIngestor(
        repository=repository,
        client=wger_client,
    )


def provide_daily_sync_service(
    *,
    repository: PostgresDal,
    withings_source: WithingsClient,
    apple_ingestor: AppleHealthIngestor,
    wger_ingestor: WgerWorkoutIngestor,
    profile_service: ProfileService | None = None,
    offline_jefit_import=None,
) -> DailySyncService:
    return DailySyncService(
        repository=repository,
        withings_source=withings_source,
        apple_ingestor=apple_ingestor,
        wger_ingestor=wger_ingestor,
        offline_jefit_import=offline_jefit_import,
        profile_service=profile_service or provide_profile_service(dal=repository),
    )


def provide_validation_service(*, dal: PostgresDal) -> ValidationService:
    pool = getattr(dal, "pool", None)
    profile_repository = (
        PostgresProfileRepository(pool=pool) if pool is not None else None
    )
    return ValidationService(dal, profile_source=profile_repository)


def provide_cycle_service() -> CycleService:
    return CycleService()


def provide_narrative_builder() -> NarrativeBuilder:
    return NarrativeBuilder()


def provide_coach_voice_service(*, payload_recorder=None) -> CoachVoiceService:
    enabled = bool(getattr(settings, "PETEEEBOT_LLM_ENABLED", False))
    client = None
    if enabled:
        client = OllamaChatClient(
            base_url=str(getattr(settings, "PETEEEBOT_LLM_BASE_URL", "http://127.0.0.1:11434")),
            model=str(getattr(settings, "PETEEEBOT_LLM_MODEL", "qwen2.5:1.5b")),
            timeout_seconds=float(getattr(settings, "PETEEEBOT_LLM_TIMEOUT_SECONDS", 30.0)),
            keep_alive=str(getattr(settings, "PETEEEBOT_LLM_KEEP_ALIVE", "30m")),
        )
    return CoachVoiceService(
        enabled=enabled,
        client=client,
        model_name=str(getattr(settings, "PETEEEBOT_LLM_MODEL", "qwen2.5:1.5b")),
        payload_recorder=payload_recorder,
    )


def provide_weekly_plan_message_builder(
    *,
    reader_source: object | None,
    renderer: object | None,
    voice_source: object | None,
    coach_state_provider: WeeklyPlanCoachStateProvider | None = None,
) -> WeeklyPlanMessageBuilder:
    """Compose the application weekly-plan port from legacy runtime collaborators."""

    resolved_renderer = renderer if renderer is not None else provide_narrative_builder()
    return WeeklyPlanPresentationService(
        reader=select_legacy_weekly_plan_reader(reader_source),
        renderer=cast(WeeklyPlanRenderer, resolved_renderer),
        voice_composer=select_legacy_weekly_plan_voice(voice_source),
        coach_state_provider=coach_state_provider,
        logger=log_utils.log_message,
    )


OrchestratorFactory = Callable[..., object]


def provide_offline_jefit_import(*, registry, credentials, reader, target_id):
    """Explicit synthetic harness only. Never registered with runtime jobs."""
    from pete_e.domain.command_target import current_target
    from pete_e.domain.provider_connection import ConnectionUnavailable
    from pete_e.infrastructure.command_target_repository import CommandTargetRepository
    from pete_e.infrastructure.jefit_evidence_repository import PostgresJefitEvidenceRepository

    targets = CommandTargetRepository(registry.pool)
    evidence = PostgresJefitEvidenceRepository(registry, credentials)

    def ingest(*, profile_id):
        active = current_target()
        if active is not None and active.id != str(target_id):
            raise ConnectionUnavailable("JEFIT command context changed")

        def run(target):
            if target.profile_id != profile_id or target.operation != "jefit_evidence_offline":
                raise ConnectionUnavailable("Offline JEFIT target required")
            binding = registry.select("jefit", profile_id=profile_id)
            return evidence.ingest(binding, reader)

        if active is not None:
            return run(active)
        with targets.execution(target_id) as (target, _):
            return run(target)

    return ingest


def prepare_offline_jefit_import(*, registry, principal, profile_id, now, mode, **options):
    """Create a new observation. Reuse the returned ID directly on retry."""
    from pete_e.domain.jefit_import import window
    from pete_e.infrastructure.command_target_repository import CommandTargetRepository

    source = registry.select("jefit", profile_id=profile_id)
    parameters = window(source.timezone_name, mode=mode, now=now, **options)
    return CommandTargetRepository(registry.pool).prepare(
        principal=principal, profile_id=source.profile_id, now=now,
        operation="jefit_evidence_offline", parameters=parameters,
    )
