"""Application owner for the versioned strength programme episode lifecycle."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Mapping, Protocol, Sequence

from pete_e.application.exceptions import ConflictError, PlanRolloverError
from pete_e.application.plan_generation_context import PlanGenerationContextAssembler
from pete_e.application.services import PlanService
from pete_e.application.strength_test import ManagedStrengthTestContext
from pete_e.domain.strength_programme import (
    CalendarStrengthStageTransitionPolicy,
    PETE_531_STRENGTH_TEMPLATE,
    StrengthEpisodeStage,
    StrengthProgrammeState,
    StrengthProgrammeStateConflict,
    StrengthProgrammeTemplate,
    StrengthSlotAssignment,
    StrengthStageKind,
    StrengthStageStatus,
)


class StrengthProgrammeRepository(Protocol):
    def get_active_for_profile(self, profile_id: int) -> StrengthProgrammeState | None: ...

    def create_episode(
        self,
        *,
        profile_id: int,
        template: StrengthProgrammeTemplate,
        start_date: date,
        assignments: Sequence[StrengthSlotAssignment],
        predecessor_episode_id: int | None = None,
    ) -> StrengthProgrammeState: ...

    def find_plans_for_stage(self, stage_id: int) -> list[dict[str, Any]]: ...

    def link_stage_plan(
        self,
        *,
        episode_id: int,
        stage_ordinal: int,
        plan_id: int,
        transition_source: str,
        transition_reason: str,
    ) -> StrengthProgrammeState: ...

    def complete_and_create_successor(
        self,
        *,
        episode_id: int,
        template: StrengthProgrammeTemplate,
        successor_start_date: date,
        assignments: Sequence[StrengthSlotAssignment],
        transition_source: str,
        transition_reason: str,
    ) -> StrengthProgrammeState: ...


class ActivePlanSource(Protocol):
    def get_active_plan(self) -> Mapping[str, Any] | None: ...

    def get_active_plan_for_profile(
        self,
        profile_id: int,
    ) -> Mapping[str, Any] | None: ...


@dataclass(frozen=True, slots=True)
class StrengthStagePlanResult:
    plan_id: int
    state: StrengthProgrammeState
    created: bool


class StrengthProgrammeEpisodeService:
    """Own episode creation, transitions, stable slots, and plan linkage."""

    def __init__(
        self,
        *,
        repository: StrengthProgrammeRepository,
        plan_service: PlanService,
        context_assembler: PlanGenerationContextAssembler,
        active_plan_source: ActivePlanSource,
        template: StrengthProgrammeTemplate = PETE_531_STRENGTH_TEMPLATE,
        transition_policy: CalendarStrengthStageTransitionPolicy | None = None,
    ) -> None:
        self.repository = repository
        self.plan_service = plan_service
        self.context_assembler = context_assembler
        self.active_plan_source = active_plan_source
        self.template = template
        self.transition_policy = (
            transition_policy or CalendarStrengthStageTransitionPolicy()
        )

    def start_episode(self, *, start_date: date) -> StrengthStagePlanResult:
        """Idempotently start the managed episode and generate its assessment plan."""

        context, profile_id = self._context_and_profile(start_date)
        existing = self.repository.get_active_for_profile(profile_id)
        if existing is not None:
            active_plan = self._get_exact_active_plan(profile_id)
            self._validate_template(existing)
            if existing.episode.start_date != start_date:
                raise ConflictError(
                    "An active strength episode already exists for this profile at a different start date.",
                    code="active_strength_episode",
                )
            return self._ensure_stage_plan(
                existing,
                existing.stage(0),
                active_plan=active_plan,
                transition_source="lets-begin",
                transition_reason="idempotent episode start",
                assessment_context=context,
            )

        from pete_e.domain.command_target import current_target
        legacy_active_plan = (
            self._get_exact_active_plan(profile_id)
            if current_target() is not None
            else self.active_plan_source.get_active_plan()
        )
        if legacy_active_plan is not None:
            raise ConflictError(
                "An active plan exists; refusing to adopt or replace it with a strength episode.",
                code="active_legacy_plan_conflict",
            )

        try:
            assignments = self.plan_service.select_strength_slot_assignments(
                self.template,
                as_of_date=start_date,
                profile_id=profile_id,
            )
            state = self.repository.create_episode(
                profile_id=profile_id,
                template=self.template,
                start_date=start_date,
                assignments=assignments,
            )
        except StrengthProgrammeStateConflict as exc:
            raise ConflictError(str(exc), code="strength_episode_conflict") from exc
        except ValueError as exc:
            raise ConflictError(
                f"Strength episode slot assignment failed: {exc}",
                code="strength_slot_assignment_failed",
            ) from exc

        return self._ensure_stage_plan(
            state,
            state.stage(0),
            active_plan=None,
            transition_source="lets-begin",
            transition_reason="new strength episode assessment",
            assessment_context=context,
        )

    def get_active_state(self, *, generation_date: date) -> StrengthProgrammeState | None:
        _, profile_id = self._context_and_profile(generation_date)
        state = self.repository.get_active_for_profile(profile_id)
        if state is not None:
            self._validate_template(state)
            self._validate_assignments(state)
        return state

    def transition_required(
        self,
        *,
        active_plan: Mapping[str, Any] | None,
        reference_date: date,
    ) -> bool:
        """Return whether calendar transition or safe partial-generation recovery is due."""

        state = self.get_active_state(generation_date=reference_date)
        if state is None:
            return False

        current = state.current_stage
        if current is None:
            stage_zero = state.stage(0)
            if stage_zero.status is not StrengthStageStatus.PENDING:
                raise ConflictError(
                    "Active strength episode has no active or pending assessment stage.",
                    code="invalid_strength_episode_state",
                )
            self._validate_pending_stage_plan_context(state, stage_zero, active_plan)
            return True

        if self._plan_matches_stage(
            active_plan,
            current,
            profile_id=state.episode.profile_id,
        ):
            return self.transition_policy.is_eligible(current, reference_date)

        next_ordinal = current.ordinal + 1
        if next_ordinal <= 3:
            pending = state.stage(next_ordinal)
            if (
                pending.status is StrengthStageStatus.PENDING
                and self._plan_matches_stage(
                    active_plan,
                    pending,
                    profile_id=state.episode.profile_id,
                )
            ):
                return True

        raise ConflictError(
            "The profile-owned active plan does not match the active strength episode stage.",
            code="strength_episode_active_plan_conflict",
        )

    def rollover_active_episode(
        self,
        *,
        reference_date: date,
        next_stage_start: date,
    ) -> StrengthStagePlanResult:
        """Advance exactly one stage, or converge a safely recoverable partial attempt."""

        state = self.get_active_state(generation_date=reference_date)
        if state is None:
            raise PlanRolloverError(
                "No active strength episode exists for episode-aware rollover.",
                code="active_strength_episode_not_found",
            )
        active_plan = self._get_exact_active_plan(state.episode.profile_id)
        current = state.current_stage

        if current is None:
            stage_zero = state.stage(0)
            self._validate_pending_stage_plan_context(state, stage_zero, active_plan)
            return self._ensure_stage_plan(
                state,
                stage_zero,
                active_plan=active_plan,
                transition_source="cycle-rollover-retry",
                transition_reason="recover successor assessment generation",
            )

        next_ordinal = current.ordinal + 1
        if next_ordinal <= 3:
            pending = state.stage(next_ordinal)
            if (
                pending.status is StrengthStageStatus.PENDING
                and self._plan_matches_stage(
                    active_plan,
                    pending,
                    profile_id=state.episode.profile_id,
                )
            ):
                return self._ensure_stage_plan(
                    state,
                    pending,
                    active_plan=active_plan,
                    transition_source="cycle-rollover-retry",
                    transition_reason="recover generated plan linkage",
                )

        if not self._plan_matches_stage(
            active_plan,
            current,
            profile_id=state.episode.profile_id,
        ):
            raise PlanRolloverError(
                "The active plan is incompatible with the authoritative strength stage.",
                code="strength_episode_active_plan_conflict",
            )
        if not self.transition_policy.is_eligible(current, reference_date):
            raise PlanRolloverError(
                f"Strength stage {current.ordinal} is not calendar-eligible for transition.",
                code="strength_stage_not_transition_eligible",
            )

        if current.ordinal < 3:
            next_stage = state.stage(current.ordinal + 1)
            if next_stage.planned_start_date != next_stage_start:
                raise PlanRolloverError(
                    "The requested rollover date disagrees with the instantiated strength stage.",
                    code="strength_stage_date_conflict",
                )
            return self._ensure_stage_plan(
                state,
                next_stage,
                active_plan=active_plan,
                transition_source="calendar-rollover",
                transition_reason=(
                    f"completed stage {current.ordinal} after {current.duration_weeks} calendar week(s)"
                ),
            )

        try:
            assignments = self.plan_service.select_strength_slot_assignments(
                self.template,
                as_of_date=next_stage_start,
                profile_id=state.episode.profile_id,
            )
            successor = self.repository.complete_and_create_successor(
                episode_id=state.episode.id,
                template=self.template,
                successor_start_date=next_stage_start,
                assignments=assignments,
                transition_source="calendar-rollover",
                transition_reason="completed Block 3; begin next assessment episode",
            )
        except StrengthProgrammeStateConflict as exc:
            raise PlanRolloverError(
                str(exc),
                code="strength_episode_completion_conflict",
            ) from exc
        except ValueError as exc:
            raise PlanRolloverError(
                f"Successor episode slot assignment failed: {exc}",
                code="strength_slot_assignment_failed",
            ) from exc

        return self._ensure_stage_plan(
            successor,
            successor.stage(0),
            active_plan=active_plan,
            transition_source="calendar-rollover",
            transition_reason="new episode assessment after Block 3",
        )

    def ensure_legacy_generation_allowed(self, *, generation_date: date) -> None:
        """Make manual legacy plan generation explicit while an episode is active."""

        state = self.get_active_state(generation_date=generation_date)
        if state is not None:
            raise ConflictError(
                "Manual plan generation is disabled while a managed strength episode is active; use rollover.",
                code="active_strength_episode",
            )

    def _ensure_stage_plan(
        self,
        state: StrengthProgrammeState,
        stage: StrengthEpisodeStage,
        *,
        active_plan: Mapping[str, Any] | None,
        transition_source: str,
        transition_reason: str,
        assessment_context: Any | None = None,
    ) -> StrengthStagePlanResult:
        if stage.generated_training_plan_id is not None:
            if (
                self._plan_id(active_plan) != stage.generated_training_plan_id
                or not self._plan_owned_by_profile(
                    active_plan,
                    state.episode.profile_id,
                )
            ):
                raise ConflictError(
                    f"Stage {stage.id} is linked to an inactive or unexpected plan.",
                    code="strength_stage_plan_conflict",
                )
            return StrengthStagePlanResult(
                plan_id=stage.generated_training_plan_id,
                state=state,
                created=False,
            )

        candidates = self.repository.find_plans_for_stage(stage.id)
        if len(candidates) > 1:
            raise ConflictError(
                f"Multiple generated plans claim strength stage {stage.id}.",
                code="duplicate_strength_stage_plan",
            )
        if candidates:
            candidate = candidates[0]
            if not self._plan_owned_by_profile(
                candidate,
                state.episode.profile_id,
            ):
                raise ConflictError(
                    f"Plan claiming stage {stage.id} is not owned by profile "
                    f"{state.episode.profile_id}.",
                    code="strength_stage_plan_owner_conflict",
                )
            plan_id = int(candidate["id"])
            try:
                linked = self.repository.link_stage_plan(
                    episode_id=state.episode.id,
                    stage_ordinal=stage.ordinal,
                    plan_id=plan_id,
                    transition_source=transition_source,
                    transition_reason=transition_reason,
                )
            except StrengthProgrammeStateConflict as exc:
                raise ConflictError(
                    str(exc),
                    code="strength_stage_plan_link_conflict",
                ) from exc
            return StrengthStagePlanResult(plan_id=plan_id, state=linked, created=False)

        self._validate_pending_stage_plan_context(state, stage, active_plan)
        metadata = self._lifecycle_metadata(state, stage)
        if stage.kind is StrengthStageKind.ASSESSMENT:
            context = assessment_context
            if context is None:
                profile_assembler = getattr(
                    self.context_assembler,
                    "assemble_for_profile",
                    None,
                )
                if not callable(profile_assembler):
                    raise ConflictError(
                        "Managed assessment generation requires exact profile context assembly.",
                        code="managed_strength_context_unavailable",
                    )
                try:
                    context = profile_assembler(
                        generation_date=stage.planned_start_date,
                        profile_id=state.episode.profile_id,
                    )
                except ValueError as exc:
                    raise ConflictError(
                        str(exc),
                        code="strength_episode_profile_conflict",
                    ) from exc
            plan_id = self.plan_service.create_and_persist_strength_test_week(
                stage.planned_start_date,
                context=context,
                lifecycle_metadata=metadata,
                managed_profile_id=state.episode.profile_id,
            )
        else:
            assessment_stage = state.stage(0)
            if (
                assessment_stage.kind is not StrengthStageKind.ASSESSMENT
                or assessment_stage.generated_training_plan_id is None
            ):
                raise ConflictError(
                    "Managed block generation requires the episode's linked "
                    "assessment plan.",
                    code="strength_assessment_plan_required",
                )
            plan_id = self.plan_service.create_next_plan_for_cycle(
                start_date=stage.planned_start_date,
                slot_assignments=state.assignment_map(),
                lifecycle_metadata=metadata,
                managed_strength_context=ManagedStrengthTestContext(
                    profile_id=state.episode.profile_id,
                    episode_id=state.episode.id,
                    assessment_stage_id=assessment_stage.id,
                    assessment_plan_id=(
                        assessment_stage.generated_training_plan_id
                    ),
                ),
            )
        try:
            linked = self.repository.link_stage_plan(
                episode_id=state.episode.id,
                stage_ordinal=stage.ordinal,
                plan_id=plan_id,
                transition_source=transition_source,
                transition_reason=transition_reason,
            )
        except StrengthProgrammeStateConflict as exc:
            raise ConflictError(
                str(exc),
                code="strength_stage_plan_link_conflict",
            ) from exc
        return StrengthStagePlanResult(plan_id=plan_id, state=linked, created=True)

    def _validate_pending_stage_plan_context(
        self,
        state: StrengthProgrammeState,
        stage: StrengthEpisodeStage,
        active_plan: Mapping[str, Any] | None,
    ) -> None:
        if stage.status is not StrengthStageStatus.PENDING:
            raise ConflictError(
                f"Strength stage {stage.id} is not pending generation.",
                code="invalid_strength_stage_state",
            )
        if self._plan_matches_stage(
            active_plan,
            stage,
            profile_id=state.episode.profile_id,
        ):
            return
        identity = self._plan_lifecycle_identity(active_plan)
        if stage.ordinal == 0:
            predecessor = state.episode.predecessor_episode_id
            if active_plan is None and predecessor is None:
                return
            if (
                predecessor is not None
                and identity is not None
                and self._plan_owned_by_profile(
                    active_plan,
                    state.episode.profile_id,
                )
                and identity.get("episode_id") == predecessor
                and identity.get("stage_ordinal") == 3
            ):
                return
        else:
            current = state.current_stage
            if current is not None and self._plan_matches_stage(
                active_plan,
                current,
                profile_id=state.episode.profile_id,
            ):
                if stage.ordinal == current.ordinal + 1:
                    return
        raise ConflictError(
            "Pending strength stage generation conflicts with the profile-owned active plan.",
            code="strength_episode_active_plan_conflict",
        )

    def _validate_template(self, state: StrengthProgrammeState) -> None:
        if (
            state.episode.template_key != self.template.key
            or state.episode.template_version != self.template.version
        ):
            raise ConflictError(
                "The active strength episode uses an unsupported template version.",
                code="unsupported_strength_template",
            )
        if len(state.stages) != 4 or tuple(stage.ordinal for stage in state.stages) != (
            0,
            1,
            2,
            3,
        ):
            raise ConflictError(
                "The active strength episode does not contain the template's four stages.",
                code="invalid_strength_episode_stages",
            )
        for stage, definition in zip(
            state.stages,
            self.template.stages,
            strict=True,
        ):
            if (
                stage.kind is not definition.kind
                or stage.block_number != definition.block_number
                or stage.duration_weeks != definition.duration_weeks
                or stage.planned_start_date
                != self.template.planned_stage_start(
                    state.episode.start_date,
                    definition.ordinal,
                )
            ):
                raise ConflictError(
                    f"Persisted strength stage {stage.id} disagrees with the template.",
                    code="invalid_strength_episode_stages",
                )
        current = state.current_stage
        if current is None:
            valid_statuses = all(
                stage.status is StrengthStageStatus.PENDING for stage in state.stages
            )
        else:
            valid_statuses = all(
                (
                    stage.status is StrengthStageStatus.COMPLETED
                    if stage.ordinal < current.ordinal
                    else stage.status is StrengthStageStatus.ACTIVE
                    if stage.ordinal == current.ordinal
                    else stage.status is StrengthStageStatus.PENDING
                )
                for stage in state.stages
            )
        if not valid_statuses:
            raise ConflictError(
                "Persisted strength stage statuses are not a valid lifecycle prefix.",
                code="invalid_strength_episode_state",
            )

    def _validate_assignments(self, state: StrengthProgrammeState) -> None:
        expected = {slot.key for slot in self.template.slots}
        actual = {assignment.slot_key for assignment in state.assignments}
        if actual != expected or len(state.assignments) != len(expected):
            raise ConflictError(
                "The active strength episode is missing a persisted slot assignment.",
                code="missing_strength_slot_assignment",
            )

    def _context_and_profile(self, generation_date: date) -> tuple[Any, int]:
        context = self.context_assembler.assemble(generation_date=generation_date)
        profile_id = context.athlete_ref.profile_id
        if (
            not isinstance(profile_id, int)
            or isinstance(profile_id, bool)
            or profile_id < 1
        ):
            raise ConflictError(
                "Strength episodes require a positive persisted profile identity; "
                "settings fallback is insufficient.",
                code="persisted_profile_required",
            )
        return context, profile_id

    @staticmethod
    def _lifecycle_metadata(
        state: StrengthProgrammeState,
        stage: StrengthEpisodeStage,
    ) -> dict[str, Any]:
        return {
            "episode_id": state.episode.id,
            "template_key": state.episode.template_key,
            "template_version": state.episode.template_version,
            "stage_id": stage.id,
            "stage_ordinal": stage.ordinal,
            "stage_kind": stage.kind.value,
            "block_number": stage.block_number,
        }

    @classmethod
    def _plan_matches_stage(
        cls,
        plan: Mapping[str, Any] | None,
        stage: StrengthEpisodeStage,
        *,
        profile_id: int,
    ) -> bool:
        identity = cls._plan_lifecycle_identity(plan)
        return bool(
            identity
            and cls._plan_owned_by_profile(plan, profile_id)
            and identity.get("episode_id") == stage.episode_id
            and identity.get("stage_id") == stage.id
            and identity.get("stage_ordinal") == stage.ordinal
        )

    @staticmethod
    def _plan_lifecycle_identity(
        plan: Mapping[str, Any] | None,
    ) -> dict[str, Any] | None:
        if not plan:
            return None
        metadata = plan.get("metadata")
        identity = metadata.get("strength_lifecycle") if isinstance(metadata, Mapping) else None
        if not isinstance(identity, Mapping):
            return None
        normalized = dict(identity)
        for key in ("episode_id", "stage_id", "stage_ordinal"):
            try:
                normalized[key] = int(normalized[key])
            except (KeyError, TypeError, ValueError):
                return None
        return normalized

    @staticmethod
    def _plan_owned_by_profile(
        plan: Mapping[str, Any] | None,
        profile_id: int,
    ) -> bool:
        if not plan:
            return False
        try:
            return int(plan.get("profile_id")) == profile_id
        except (TypeError, ValueError):
            return False

    def _get_exact_active_plan(
        self,
        profile_id: int,
    ) -> Mapping[str, Any] | None:
        getter = getattr(self.active_plan_source, "get_active_plan_for_profile", None)
        if not callable(getter):
            raise ConflictError(
                "Exact profile-owned active-plan selection is unavailable.",
                code="profile_active_plan_reader_unavailable",
            )
        return getter(profile_id)

    @staticmethod
    def _plan_id(plan: Mapping[str, Any] | None) -> int | None:
        if not plan:
            return None
        try:
            return int(plan.get("id") or plan.get("plan_id"))
        except (TypeError, ValueError):
            return None


__all__ = [
    "StrengthProgrammeEpisodeService",
    "StrengthProgrammeRepository",
    "StrengthStagePlanResult",
]
