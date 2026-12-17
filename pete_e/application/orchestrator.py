# pete_e/application/orchestrator.py
"""
Main orchestrator for Pete-Eebot's core logic.
Delegates tasks to specialized services for clarity and maintainability.
"""
from __future__ import annotations
from pete_e.domain.workout_switch import fenced, reporting_allowed, require_programming, switch_for
from pete_e.domain.command_target import current_target, local_today

from datetime import date, datetime, timedelta
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Sequence

from pete_e.application.exceptions import (
    ApplicationError,
    DataAccessError,
)
from pete_e.application.composition import (
    provide_coach_voice_service,
    provide_metrics_service,
    provide_narrative_builder,
    provide_profile_service,
    provide_validation_service,
    provide_weekly_plan_message_builder,
)
from pete_e.application.coach_voice import CoachVoiceFact, CoachVoiceRequest, CoachVoiceService
from pete_e.application.daily_summary import (
    DailySummaryRenderProfile,
    DailySummarySupplementalBuilder,
    append_summary_line,
)
from pete_e.application.collaborator_contracts import (
    DataAccessContract,
    MessagingContract,
    SyncContract,
    ValidationContract,
)
from pete_e.application.plan_read_model import PlanReadModel
from pete_e.application.dated_training import describe, read_training
from pete_e.application.profile_service import ProfileService
from pete_e.application.profile_health import ProfileHealthReader
from pete_e.application.profile_running import ProfileRunningReader
from pete_e.application.validation_service import ValidationService
from pete_e.application.weekly_plan_context import provide_weekly_plan_coach_state
from pete_e.application.weekly_plan_message import WeeklyPlanMessageBuilder
from pete_e.config import settings
from pete_e.application.workflows import (
    DailySyncWorkflow,
    TrainerMessageWorkflow,
    WeeklyCalibrationWorkflow,
)
from pete_e.application.workflows.daily_sync import DailyAutomationResult
from pete_e.application.workflows.weekly_calibration import WeeklyCalibrationResult
from pete_e.domain.daily_sync import DailySyncService
from pete_e.domain.morning_coach import build_morning_training_adjustment
from pete_e.domain.narrative_builder import NarrativeBuilder, build_daily_narrative
from pete_e.domain.profile import UserProfile, profile_from_settings
from pete_e.infrastructure import log_utils
from pete_e.infrastructure.di_container import Container, get_container
from pete_e.infrastructure.postgres_dal import PostgresDal
from pete_e.infrastructure.telegram_client import TelegramClient
from pete_e.utils.coercion import coerce_decimal_to_float


@dataclass(frozen=True)
class _DailySummaryDraft:
    target: date
    action_date: date
    fallback_message: str
    metrics_payload: Dict[str, Any]
    profile: UserProfile | None = None
    health_reader: ProfileHealthReader | None = None
    guidance: str | None = None
    nutrition_line: str | None = None
    supplemental_lines: tuple[str, ...] = ()


def _build_metrics_overview_payload(
    *, columns: Sequence[str], rows: Iterable[Sequence[Any]], reference_date: date
) -> Dict[str, Any]:
    metrics: Dict[str, Dict[str, Any]] = {}
    for raw_row in rows or []:
        entry = {str(column): coerce_decimal_to_float(raw_row[idx]) for idx, column in enumerate(columns)}
        metric_name = entry.get("metric_name")
        if not metric_name:
            continue
        metrics[str(metric_name)] = entry

    return {
        "reference_date": reference_date,
        "metrics": metrics,
    }
    """Perform build metrics overview payload."""


class Orchestrator:
    """Coordinates Pete-Eebot workflows by delegating to application services."""

    def __init__(
        self,
        *,
        container: Container | None = None,
        validation_service: ValidationContract | None = None,
        telegram_client: MessagingContract | None = None,
        narrative_builder: NarrativeBuilder | None = None,
        dal: DataAccessContract | None = None,
        daily_sync_service: SyncContract | None = None,
        voice_service: CoachVoiceService | None = None,
        weekly_plan_message_builder: WeeklyPlanMessageBuilder | None = None,
        profile_service: ProfileService | None = None,
    ):
        """Initialize orchestrator dependencies."""
        from pete_e.application.command_composition import command_container
        container = container or (command_container() if current_target() is not None else get_container())

        # Resolve shared dependencies
        self.dal = dal or container.resolve(PostgresDal)
        self.profile_service = profile_service or (
            provide_profile_service(dal=self.dal)
            if dal is not None
            else self._resolve_profile_service(container)
        )
        self.daily_sync_service = daily_sync_service or container.resolve(DailySyncService)
        self.validation_service = validation_service or self._resolve_validation_service(container)
        try:
            self.telegram_client = telegram_client or container.resolve(TelegramClient)
        except KeyError:
            self.telegram_client = telegram_client
            if self.telegram_client is None:
                log_utils.warn(
                    "TelegramClient dependency is unavailable; Telegram sends will be disabled."
                )

        self.narrative_builder = narrative_builder or provide_narrative_builder()
        payload_recorder = getattr(self.dal, "record_coach_voice_payload", None)
        self.voice_service = voice_service or provide_coach_voice_service(
            payload_recorder=payload_recorder if callable(payload_recorder) else None
        )
        self.weekly_plan_message_builder = (
            weekly_plan_message_builder
            or provide_weekly_plan_message_builder(
                reader_source=self.dal,
                renderer=self.narrative_builder,
                voice_source=self.voice_service,
                coach_state_provider=provide_weekly_plan_coach_state(self.dal),
            )
        )

        self.weekly_calibration_workflow = WeeklyCalibrationWorkflow(self.validation_service)
        self.daily_sync_workflow = DailySyncWorkflow(
            daily_sync_service=self.daily_sync_service,
            send_message=self.send_telegram_message,
            summary_builder=self,
        )
        self.trainer_message_workflow = TrainerMessageWorkflow(
            dal=self.dal,
            build_context=self._build_trainer_context,
        )

    def _resolve_validation_service(self, container: Container) -> ValidationContract:
        try:
            return container.resolve(ValidationService)
        except KeyError:
            return provide_validation_service(dal=self.dal)

    def _resolve_profile_service(self, container: Container) -> ProfileService:
        try:
            return container.resolve(ProfileService)
        except KeyError:
            return provide_profile_service(dal=self.dal)

    def run_weekly_calibration(
        self,
        reference_date: date,
        *,
        profile_id: int | None = None,
    ) -> WeeklyCalibrationResult:
        """Runs validation and progression on the upcoming week."""
        require_programming()
        return self.weekly_calibration_workflow.run(
            reference_date,
            profile_id=profile_id,
        )

    def run_daily_sync(self, days: int):
        """Orchestrates the daily sync of all data sources."""
        return self.daily_sync_workflow.run_daily_sync(days)

    def run_withings_only_sync(self, days: int):
        """Runs only the Withings portion of the sync and refreshes views."""
        result = self.daily_sync_service.run_withings_only(days=days)
        return result.as_tuple()

    def run_end_to_end_day(
        self,
        *,
        days: int = 1,
        summary_date: date | None = None,
    ) -> DailyAutomationResult:
        """Run the daily sync and, when appropriate, send the daily summary."""
        return self.daily_sync_workflow.run(
            days=days,
            summary_date=summary_date,
            orchestrator=self,
        )

    def close(self):
        """Closes any open connections, like the database pool."""
        if current_target() is None:
            self.dal.close()

    # ------------------------------------------------------------------
    # Messaging helpers
    # ------------------------------------------------------------------

    def get_daily_summary(self, target_date: date | None = None) -> str:
        """Return the deterministic morning narrative fallback for the chosen day."""

        return self._build_daily_summary_draft(target_date=target_date).fallback_message

    def build_daily_summary_message(self, target_date: date | None = None) -> str:
        """Return the Telegram-ready daily summary, using Ollama when enabled."""

        if not reporting_allowed():
            return self.get_daily_summary(target_date)
        draft = self._build_daily_summary_draft(target_date=target_date)
        profile_id = draft.profile.id if draft.profile else self._default_profile_id()
        if fenced() or switch_for(self.dal, profile_id):
            return draft.fallback_message
        request = self._build_daily_voice_request(draft)
        composer = getattr(self.voice_service, "compose", None)
        if callable(composer):
            return composer(request, fallback_message=draft.fallback_message)
        return self.voice_service.rewrite(draft.fallback_message)

    def build_weekly_plan_message(
        self,
        *,
        target_date: date | None = None,
        current_date: date | None = None,
    ) -> str:
        """Return the Telegram-ready weekly plan through the application port."""

        return self.weekly_plan_message_builder.build_message(
            target_date=target_date,
            current_date=current_date,
        )

    def _build_daily_summary_draft(self, target_date: date | None = None) -> _DailySummaryDraft:
        """Build deterministic daily summary content and structured context."""

        target = target_date or (local_today(date.today) - timedelta(days=1))
        profile = self._resolve_daily_summary_profile(target)
        health_reader = (
            ProfileHealthReader(self.dal, profile, target_date=target)
            if profile is not None
            else None
        )

        try:
            if health_reader is not None:
                columns, rows = health_reader.get_metrics_overview(target)
            else:
                columns, rows = [], []
        except ApplicationError:
            raise
        except Exception as exc:  # pragma: no cover - defensive guard
            message = f"Failed to load metrics overview for {target.isoformat()}: {exc}"
            log_utils.error(message)
            raise DataAccessError(message) from exc

        metrics_payload = _build_metrics_overview_payload(
            columns=columns or [],
            rows=rows or [],
            reference_date=target,
        )

        builder = self.narrative_builder or NarrativeBuilder()
        try:
            if hasattr(builder, "build_daily_narrative"):
                report = builder.build_daily_narrative(metrics_payload)
            else:
                report = build_daily_narrative(metrics=metrics_payload)
        except Exception as exc:  # pragma: no cover - defensive guard
            message = f"Failed to build daily narrative for {target.isoformat()}: {exc}"
            log_utils.error(message)
            raise ApplicationError(message) from exc

        action_date = local_today(date.today) if target_date is None else target
        guidance = self._build_morning_training_guidance(
            report_date=target,
            action_date=action_date,
            resolved_profile=profile,
        )
        nutrition_line = (
            self._build_nutrition_summary_line(target, profile_id=profile.id)
            if profile is not None
            else None
        )
        supplemental_lines = tuple(
            self._build_daily_supplemental_lines(
                target,
                health_source=health_reader,
            )
        )

        combined = report.rstrip()
        if guidance:
            combined = f"{combined}\n\n{guidance}"
        if nutrition_line:
            combined = f"{combined}\n\n{nutrition_line}"
        for line in supplemental_lines:
            combined = self._append_line(combined, line)

        return _DailySummaryDraft(
            target=target,
            action_date=action_date,
            fallback_message=combined,
            metrics_payload=metrics_payload,
            profile=profile,
            health_reader=health_reader,
            guidance=guidance,
            nutrition_line=nutrition_line,
            supplemental_lines=supplemental_lines,
        )

    def _build_daily_voice_request(self, draft: _DailySummaryDraft) -> CoachVoiceRequest:
        coach_state = (
            self._load_coach_state_context(
                draft.target,
                resolved_profile=draft.profile,
                health_reader=draft.health_reader,
            )
            if draft.profile is not None
            else {}
        )
        profile = coach_state.get("profile") if isinstance(coach_state, dict) else {}
        if not isinstance(profile, dict):
            profile = {}

        facts: list[CoachVoiceFact] = []
        if draft.guidance:
            facts.append(
                CoachVoiceFact(
                    id="training_guidance",
                    text=draft.guidance,
                    source="morning_training_adjustment",
                    required=True,
                )
            )
        if draft.nutrition_line:
            facts.append(
                CoachVoiceFact(
                    id="nutrition_summary",
                    text=draft.nutrition_line,
                    source="nutrition_log",
                    confidence="estimated",
                    required=False,
                )
            )
        for idx, line in enumerate(draft.supplemental_lines, start=1):
            facts.append(
                CoachVoiceFact(
                    id=f"supplemental_context_{idx}",
                    text=line,
                    source="daily_summary_context",
                    required=False,
                )
            )

        return CoachVoiceRequest(
            message_type="daily_summary",
            intent="morning coaching check-in",
            audience={
                "name": profile.get("display_name") or "Ric",
                "timezone": profile.get("timezone") or "Europe/London",
            },
            dates={
                "report_date": draft.target.isoformat(),
                "action_date": draft.action_date.isoformat(),
            },
            metrics_report=draft.metrics_payload,
            coach_state=coach_state,
            goals=coach_state.get("goal_state", {}) if isinstance(coach_state, dict) else {},
            recent_context={
                "plan_context": coach_state.get("plan_context", {}) if isinstance(coach_state, dict) else {},
                "recent_workouts": coach_state.get("recent_workouts", {}) if isinstance(coach_state, dict) else {},
                "nutrition": coach_state.get("nutrition", {}) if isinstance(coach_state, dict) else {},
                "supplemental_lines": list(draft.supplemental_lines),
            },
            deterministic_decisions={
                "readiness_state": (
                    coach_state.get("summary", {}).get("readiness_state")
                    if isinstance(coach_state.get("summary"), dict)
                    else None
                )
                if isinstance(coach_state, dict)
                else None,
                "morning_training_guidance": draft.guidance,
            },
            constraints_and_warnings=list(
                coach_state.get("coaching_notes", []) if isinstance(coach_state, dict) else []
            ),
            must_include_facts=facts,
            style={
                "channel": "telegram",
                "voice": "Pete",
                "tone": "personal, direct, natural, encouraging",
                "max_words": 180,
                "format": "short text message with compact paragraphs or bullets",
            },
        )

    def _load_coach_state_context(
        self,
        target: date,
        *,
        resolved_profile: UserProfile | None = None,
        health_reader: ProfileHealthReader | None = None,
    ) -> Dict[str, Any]:
        try:
            from pete_e.domain.auth import trusted_profile_reader

            return provide_metrics_service(
                dal=self.dal,
                profile_service=getattr(self, "profile_service", None),
            ).coach_state(
                target.isoformat(),
                principal=trusted_profile_reader("morning-orchestrator"),
                resolved_profile=resolved_profile,
                health_reader=health_reader,
            )
        except Exception as exc:  # pragma: no cover - context should not block fallback
            log_utils.warn(f"Failed to load structured coach state for voice context: {exc}")
            return {}

    def _resolve_daily_summary_profile(self, target_date: date) -> UserProfile | None:
        try:
            from pete_e.domain.auth import trusted_profile_reader

            profile_service = getattr(self, "profile_service", None)
            if profile_service is None:
                profile_service = provide_profile_service(dal=self.dal)
            return profile_service.resolve_profile(
                principal=trusted_profile_reader("morning-orchestrator")
            )
        except Exception as exc:  # pragma: no cover - defensive guard
            log_utils.warn(
                "Failed to resolve the health and nutrition profile for "
                f"{target_date.isoformat()}: {exc}"
            )
            if current_target() is not None:
                raise
            return None

    def _build_nutrition_summary_line(
        self,
        target_date: date,
        *,
        profile_id: int | None,
    ) -> str | None:
        loader = getattr(self.dal, "get_nutrition_daily_summary_for_profile", None)
        if not callable(loader):
            log_utils.warn(
                f"Failed to load nutrition summary for {target_date.isoformat()}: "
                "Profile-aware nutrition persistence is unavailable."
            )
            return None

        try:
            summary = loader(profile_id, target_date) or {}
        except Exception as exc:  # pragma: no cover - defensive guard
            log_utils.warn(f"Failed to load nutrition summary for {target_date.isoformat()}: {exc}")
            return None

        meals = int(summary.get("meals_logged") or 0)
        if meals <= 0:
            return None

        calories = coerce_decimal_to_float(summary.get("calories_est"))
        protein = coerce_decimal_to_float(summary.get("protein_g"))
        carbs = coerce_decimal_to_float(summary.get("carbs_g"))
        fat = coerce_decimal_to_float(summary.get("fat_g"))

        if None in (calories, protein, carbs, fat):
            return None

        return (
            "Yesterday you logged "
            f"{calories:.0f} kcal with macros at {protein:.0f}g protein, "
            f"{carbs:.0f}g carbs, and {fat:.0f}g fat."
        )

    def _build_daily_supplemental_lines(
        self,
        target: date,
        *,
        health_source: object | None = None,
    ) -> List[str]:
        if health_source is None:
            return []
        return list(
            self._daily_summary_supplemental_builder(health_source).build_lines(target)
        )

    def _daily_summary_supplemental_builder(
        self,
        source: object | None = None,
    ) -> DailySummarySupplementalBuilder:
        return DailySummarySupplementalBuilder(
            getattr(self, "dal", None) if source is None else source,
            profile=DailySummaryRenderProfile.PRODUCTION,
            warning_sink=log_utils.warn,
        )

    def _format_body_age_line(self, target: date) -> str | None:
        return self._daily_summary_supplemental_builder().format_body_age_line(target)

    def _format_body_comp_line(self, target: date) -> str | None:
        return self._daily_summary_supplemental_builder().format_body_composition_line(
            target
        )

    def _format_hrv_line(self, target: date) -> str | None:
        return self._daily_summary_supplemental_builder().format_hrv_line(target)

    def _build_trend_paragraph(self, target: date) -> str | None:
        return self._daily_summary_supplemental_builder().build_trend_paragraph(target)

    def _collect_trend_samples(self, target: date) -> list[tuple[date, dict]]:
        return self._daily_summary_supplemental_builder().collect_trend_samples(target)

    @staticmethod
    def _append_line(base: str | None, addition: str) -> str:
        return append_summary_line(base, addition)

    def build_trainer_message(self, message_date: date | None = None) -> str:
        """Compose Pierre's trainer check-in for the supplied date."""
        trainer_context = self.trainer_message_workflow.build_message_context(message_date)
        if trainer_context.context.get("jefit"):
            return trainer_context.fallback_message
        coach_state = self._load_coach_state_context(trainer_context.target)
        profile = coach_state.get("profile") if isinstance(coach_state, dict) else {}
        if not isinstance(profile, dict):
            profile = {}
        session_type = trainer_context.context.get("today_session_type")
        facts: list[CoachVoiceFact] = []
        if session_type:
            facts.append(
                CoachVoiceFact(
                    id="today_session",
                    text=f"Today's session context: {session_type}",
                    source="training_plan",
                    required=True,
                )
            )

        request = CoachVoiceRequest(
            message_type="trainer_summary",
            intent="trainer-style daily check-in",
            audience={
                "name": profile.get("display_name") or trainer_context.context.get("user_name") or "Ric",
                "timezone": profile.get("timezone") or "Europe/London",
            },
            dates={
                "message_date": trainer_context.target.isoformat(),
            },
            metrics_report={
                "reference_date": trainer_context.target.isoformat(),
                "metrics": trainer_context.metrics,
            },
            coach_state=coach_state,
            goals=coach_state.get("goal_state", {}) if isinstance(coach_state, dict) else {},
            recent_context={
                "trainer_context": trainer_context.context,
                "plan_context": coach_state.get("plan_context", {}) if isinstance(coach_state, dict) else {},
                "recent_workouts": coach_state.get("recent_workouts", {}) if isinstance(coach_state, dict) else {},
            },
            deterministic_decisions={
                "session_context": session_type,
                "readiness_state": (
                    coach_state.get("summary", {}).get("readiness_state")
                    if isinstance(coach_state.get("summary"), dict)
                    else None
                )
                if isinstance(coach_state, dict)
                else None,
            },
            constraints_and_warnings=list(
                coach_state.get("coaching_notes", []) if isinstance(coach_state, dict) else []
            ),
            must_include_facts=facts,
            style={
                "channel": "telegram",
                "voice": "Pierre",
                "tone": "direct trainer, light franglais, natural, personal",
                "max_words": 180,
                "format": "short text message with compact paragraphs",
            },
        )
        composer = getattr(self.voice_service, "compose", None)
        if callable(composer):
            return composer(request, fallback_message=trainer_context.fallback_message)
        return self.voice_service.rewrite(trainer_context.fallback_message)

    def send_telegram_message(self, message: str) -> bool:
        """Proxy to the Telegram client while providing defensive logging."""

        if not reporting_allowed():
            return False
        if not message or not message.strip():
            log_utils.warn("Skipping Telegram send because the message was empty.")
            return False

        if self.telegram_client is None:
            log_utils.warn("No Telegram client available; cannot send message.")
            return False

        try:
            return bool(self.telegram_client.send_message(message))
        except Exception as exc:  # pragma: no cover - defensive guard
            log_utils.error(f"Telegram send failed: {exc}")
            return False

    def _build_morning_training_guidance(
        self,
        *,
        report_date: date,
        action_date: date,
        resolved_profile: UserProfile | None = None,
    ) -> str | None:
        """Return session-specific coaching advice for the morning report."""

        dal = getattr(self, "dal", None)
        if dal is None or not reporting_allowed():
            return None
        profile_id = resolved_profile.id if resolved_profile else self._default_profile_id()
        training = read_training(dal, profile_id)
        if training:
            return f"JEFIT · {action_date} · {describe(training.day(action_date))}"
        if fenced():
            return None

        plan_context = self._resolve_daily_plan_context(action_date)
        owner_profile_id = (
            plan_context.get("profile_id")
            if plan_context is not None
            else (resolved_profile.id if resolved_profile is not None else None)
        )
        health_profile = self._resolve_plan_health_profile(
            owner_profile_id,
            resolved_profile=resolved_profile,
        )
        if health_profile is None:
            return None

        try:
            history_start = action_date - timedelta(days=180)
            history_end = min(report_date, action_date - timedelta(days=1))
            historical_rows = ProfileHealthReader(
                dal,
                health_profile,
                target_date=history_end,
                include_global_strength=False,
            ).get_historical_data(history_start, history_end)
        except Exception as exc:  # pragma: no cover - defensive guard
            log_utils.warn(
                "Failed to load profile-scoped readiness history; "
                f"training guidance is unavailable ({type(exc).__name__})."
            )
            return None

        try:
            recent_runs = ProfileRunningReader(
                dal,
                health_profile,
            ).get_recent_running_workouts(
                days=90,
                end_date=history_end,
            )
        except Exception as exc:  # pragma: no cover - defensive guard
            log_utils.warn(
                "Failed to load profile-scoped running workouts; using empty "
                f"running history ({type(exc).__name__})."
            )
            recent_runs = []

        plan_rows = self._load_daily_plan_rows(action_date, plan_context=plan_context)

        adjustment = build_morning_training_adjustment(
            health_metrics=historical_rows,
            recent_runs=recent_runs,
            action_date=action_date,
            plan_rows=plan_rows,
        )
        if adjustment is None or not adjustment.message:
            return None

        message = adjustment.message
        return message

    def _resolve_plan_health_profile(
        self,
        profile_id: object,
        *,
        resolved_profile: UserProfile | None,
    ) -> UserProfile | None:
        """Resolve health identity from a selected plan owner, never a new default."""

        if profile_id is None:
            return None if current_target() is not None else profile_from_settings(settings)
        if isinstance(profile_id, bool):
            return None
        try:
            resolved_id = int(profile_id)
        except (TypeError, ValueError):
            return None
        if resolved_profile is not None and resolved_profile.id == resolved_id:
            return resolved_profile
        repository = getattr(getattr(self, "profile_service", None), "repository", None)
        loader = getattr(repository, "get_profile_by_id", None)
        if not callable(loader):
            return None
        try:
            profile = loader(resolved_id)
        except Exception:
            return None
        return profile if profile is not None and profile.id == resolved_id else None

    def _load_daily_plan_rows(
        self,
        action_date: date,
        *,
        plan_context: Dict[str, Any] | None,
    ) -> List[Dict[str, Any]]:
        """Load rich plan rows for today, falling back to the lightweight day view."""

        if plan_context is not None:
            loader = getattr(self.dal, "get_plan_week_rows", None)
            if callable(loader):
                try:
                    rows = list(
                        loader(
                            plan_context["plan_id"],
                            plan_context["week_number"],
                        )
                        or []
                    )
                except Exception as exc:  # pragma: no cover - defensive guard
                    log_utils.warn(f"Failed to load rich plan rows for morning coaching: {exc}")
                else:
                    day_number = action_date.isoweekday()
                    day_rows = [
                        row
                        for row in rows
                        if self._coerce_positive_int(row.get("day_of_week")) == day_number
                    ]
                    if day_rows:
                        return day_rows

        return list(self._load_plan_for_day(action_date))

    def _resolve_daily_plan_context(self, action_date: date) -> Dict[str, Any] | None:
        """Resolve active plan details needed to read the stored week."""

        loader = getattr(
            self.dal,
            "get_effective_active_plan_for_default_profile",
            None,
        )
        if not callable(loader):
            loader = getattr(self.dal, "get_active_plan", None)
        if not callable(loader):
            return None
        try:
            active_plan = loader()
        except Exception as exc:  # pragma: no cover - defensive guard
            log_utils.warn(f"Failed to resolve active plan for morning coaching: {exc}")
            return None
        if not active_plan:
            return None

        plan_id = active_plan.get("id") or active_plan.get("plan_id")
        plan_start = self._coerce_date(active_plan.get("start_date"))
        if not plan_id or plan_start is None:
            return None

        week_number = self._plan_week_index(plan_start, action_date)
        if week_number is None:
            return None
        plan_weeks = self._coerce_positive_int(active_plan.get("weeks"))
        if plan_weeks is not None and week_number > plan_weeks:
            return None

        return {
            "plan_id": int(plan_id),
            "profile_id": active_plan.get("profile_id"),
            "week_number": week_number,
            "week_start": plan_start + timedelta(days=(week_number - 1) * 7),
        }

    def _build_trainer_context(self, target: date) -> Dict[str, Any]:
        """Construct contextual hints for the trainer narrative."""

        context: Dict[str, Any] = {}
        profile_id = self._default_profile_id()
        if not reporting_allowed():
            return {"jefit": True, "today_session_type": "Schedule unknown"}
        preview = PlanReadModel(self.dal).plan_for_day(target, profile_id=profile_id)
        if "jefit_schedule" in preview:
            return {"jefit": True, "today_session_type": describe(preview["jefit_schedule"][0])}
        if fenced():
            return {"jefit": True, "today_session_type": "Schedule unknown"}
        session_description = self._summarise_session(preview["rows"])
        if session_description:
            context["today_session_type"] = session_description
        return context

    def _load_plan_for_day(self, target: date) -> Iterable[Dict[str, Any]]:
        """Fetch normalized plan context rows for the given day."""

        dal = getattr(self, "dal", None)
        if dal is None:
            return []

        try:
            profile_id = self._default_profile_id()
            reader_name = (
                "get_plan_for_day_for_profile"
                if profile_id is not None
                else "get_plan_for_day"
            )
            if not callable(getattr(dal, reader_name, None)):
                return []
            return PlanReadModel(dal).load_day_context(
                target,
                profile_id=profile_id,
            )
        except Exception as exc:  # pragma: no cover - defensive guard
            log_utils.warn(f"Failed to load plan for {target.isoformat()}: {exc}")
            return []

    def _default_profile_id(self) -> int | None:
        getter = getattr(self.dal, "get_default_profile_id", None)
        if not callable(getter):
            return None
        return getter()

    @staticmethod
    def _extract_running_plan_names(plan_rows: Iterable[Dict[str, Any]]) -> List[str]:
        """Return unique plan exercise names that look like running sessions."""

        run_tokens = (
            "run",
            "jog",
            "interval",
            "tempo",
            "fartlek",
            "sprint",
            "hill",
            "track",
            "5k",
            "10k",
            "marathon",
        )
        names: List[str] = []
        for row in plan_rows:
            raw_name = row.get("exercise_name")
            if not raw_name:
                continue
            label = str(raw_name).strip()
            if not label:
                continue
            lowered = label.lower()
            if not any(token in lowered for token in run_tokens):
                continue
            if label in names:
                continue
            names.append(label)
        return names

    def _summarise_session(self, plan_rows: Iterable[Dict[str, Any]]) -> str | None:
        """Generate a short descriptor for the day's planned training."""

        rows = list(plan_rows)
        if not rows:
            return "Repos"

        seen: List[str] = []
        for row in rows:
            name = row.get("exercise_name")
            if not name:
                continue
            label = str(name).strip()
            if not label:
                continue
            if label not in seen:
                seen.append(label)
            if len(seen) == 3:
                break

        if not seen:
            return "Seance d'entraînement"
        if len(seen) == 1:
            return seen[0]
        if len(seen) == 2:
            return f"{seen[0]} & {seen[1]}"
        return f"{seen[0]}, {seen[1]} + more"


    @staticmethod
    def _plan_week_index(start_date: date | None, reference_date: date) -> int | None:
        """Return the 1-based week index for the supplied start and reference dates."""

        if start_date is None:
            return None

        delta_days = (reference_date - start_date).days
        if delta_days < 0:
            return None
        return (delta_days // 7) + 1

    @staticmethod
    def _coerce_date(value: Any) -> date | None:
        """Best-effort conversion of DAL payloads to ``date`` objects."""

        if isinstance(value, date):
            return value
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, str):
            try:
                return date.fromisoformat(value)
            except ValueError:
                return None
        return None

    @staticmethod
    def _coerce_positive_int(value: Any) -> int | None:
        """Helper shared with plan snapshots to keep log payloads legible."""

        try:
            candidate = int(value)
        except (TypeError, ValueError):
            return None
        return candidate if candidate > 0 else None
