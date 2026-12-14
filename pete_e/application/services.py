# pete_e/application/services.py
"""
Contains high-level services that orchestrate domain logic and infrastructure.
This layer is responsible for coordinating tasks like plan creation and export.
"""

from __future__ import annotations
from datetime import date
from typing import Any, Dict, List, Mapping
import math

from pete_e.domain.workout_switch import require_programming
from pete_e.application.exceptions import ConflictError
from pete_e.application.plan_generation_context import (
    PlanGenerationContextAssembler,
)
from pete_e.application.strength_test import (
    ManagedStrengthTestContext,
    StrengthTestService,
)
from pete_e.domain.command_target import current_target
from pete_e.domain.plan_factory import PlanFactory
from pete_e.domain.plan_generation_context import PlanGenerationContext
from pete_e.domain.prescription_validation import (
    PrescriptionValidationError,
    calculate_target_weight,
    validate_plan_prescriptions,
    validate_training_maxes,
)
from pete_e.domain import schedule_rules
from pete_e.domain.strength_programme import (
    StrengthProgrammeTemplate,
    StrengthSlotAssignment,
)
from pete_e.infrastructure.mappers import PlanMapper
from pete_e.infrastructure.postgres_dal import PostgresDal
from pete_e.infrastructure import log_utils

class PlanService:
    """Service for creating and managing training plans."""

    def __init__(
        self,
        dal: PostgresDal,
        *,
        context_assembler: PlanGenerationContextAssembler | None = None,
    ):
        """Initializes the service with a data access layer."""
        self.dal = dal
        if context_assembler is None:
            from pete_e.application.composition import (
                provide_plan_generation_context_assembler,
            )

            context_assembler = provide_plan_generation_context_assembler(dal=dal)
        self.context_assembler = context_assembler
        self.factory = PlanFactory(plan_repository=self.dal)
        self.plan_mapper = PlanMapper()
        self.strength_test_service = StrengthTestService(dal)

    def _generation_snapshot(
        self,
        start_date: date,
        context: PlanGenerationContext | None,
        managed_profile_id: int | None,
    ) -> PlanGenerationContext:
        target = current_target()
        if (
            target
            and managed_profile_id is not None
            and managed_profile_id != target.profile_id
        ):
            raise ConflictError(
                "Command and managed profile disagree", code="command_profile_conflict"
            )
        if context is None:
            if managed_profile_id is None:
                context = self.context_assembler.assemble(generation_date=start_date)
            else:
                context = self.context_assembler.assemble_for_profile(
                    generation_date=start_date, profile_id=managed_profile_id
                )
        if context.generation_date != start_date:
            raise ConflictError(
                "Snapshot start date mismatch", code="generation_date_conflict"
            )
        if (
            managed_profile_id is not None
            and context.athlete_ref.profile_id != managed_profile_id
        ):
            raise ConflictError(
                "Managed plan ownership disagrees with the assembled athlete context.",
                code="managed_strength_profile_conflict",
            )
        if context.command_id != (target.id if target else None):
            raise ConflictError(
                "Snapshot belongs to a different command",
                code="command_profile_conflict",
            )
        if target and (
            context.athlete_ref.profile_id != target.profile_id
            or context.command_day != target.local_date
            or context.timezone_name != target.timezone_name
        ):
            raise ConflictError(
                "Snapshot disagrees with command", code="command_profile_conflict"
            )
        require_programming(self.dal, context.athlete_ref.profile_id)
        validate_training_maxes(context.training_maxes)
        return context

    def create_and_persist_531_block(
        self,
        start_date: date,
        *,
        context: PlanGenerationContext | None = None,
        slot_assignments: Mapping[str, StrengthSlotAssignment] | None = None,
        lifecycle_metadata: Dict[str, Any] | None = None,
        managed_profile_id: int | None = None,
    ) -> int:
        """
        Creates and persists a new 4-week 5/3/1 block.
        Orchestrates fetching TMs, building the plan object, and saving it.
        """
        require_programming()
        saved = self._retained_command_plan()
        if saved is not None:
            return saved
        log_utils.info(f"Creating new 5/3/1 block starting {start_date.isoformat()}...")
        context = self._generation_snapshot(start_date, context, managed_profile_id)
        tms = context.copy_training_maxes()

        generation_kwargs: Dict[str, Any] = {
            "snapshot": context,
        }
        if context.athlete_ref.profile_id is not None:
            generation_kwargs["profile_id"] = context.athlete_ref.profile_id
        if slot_assignments is not None:
            generation_kwargs["slot_assignments"] = slot_assignments
        plan_dict = self.factory.create_unified_531_block_plan(
            context.generation_date,
            tms,
            **generation_kwargs,
        )
        self._add_generation_context_metadata(plan_dict, context)
        self._add_lifecycle_metadata(plan_dict, lifecycle_metadata)
        self._audit_planner_feature_flag_effects(
            plan_dict,
            start_date=context.generation_date,
        )
        if context.athlete_ref.profile_id is not None:
            from pete_e.domain.performance_targets import prepare_generated
            prepare_generated(plan_dict, self.dal, context.athlete_ref.profile_id)
        plan_entity = self.plan_mapper.from_dict(plan_dict)
        validate_plan_prescriptions(plan_entity)
        payload = self.plan_mapper.to_persistence_payload(plan_entity)

        plan_id = self._save_plan(
            payload,
            context=context,
            managed_profile_id=managed_profile_id,
        )
        log_utils.info(f"Successfully created and persisted plan_id: {plan_id}")
        return plan_id

    def _audit_planner_feature_flag_effects(self, plan_dict: Dict[str, Any], *, start_date: date) -> None:
        metadata = plan_dict.get("metadata") if isinstance(plan_dict, dict) else {}
        if not isinstance(metadata, dict):
            return
        overrides = metadata.get("planner_feature_flag_overrides")
        effects = metadata.get("planner_feature_flag_effects")
        if not overrides or not effects:
            return
        log_utils.log_checkpoint(
            checkpoint="planner_feature_flags",
            outcome="applied",
            correlation={
                "workflow": "plan_generation",
                "start_date": start_date.isoformat(),
            },
            summary={
                "flags": overrides,
                "effects": effects,
            },
            tag="AUDIT",
        )

    def create_and_persist_strength_test_week(
        self,
        start_date: date,
        *,
        context: PlanGenerationContext | None = None,
        lifecycle_metadata: Dict[str, Any] | None = None,
        managed_profile_id: int | None = None,
    ) -> int:
        """Creates and persists a new 1-week strength test plan."""
        require_programming()
        saved = self._retained_command_plan()
        if saved is not None:
            return saved
        log_utils.info(f"Creating new strength test week starting {start_date.isoformat()}...")
        context = self._generation_snapshot(start_date, context, managed_profile_id)
        tms = context.copy_training_maxes()
        plan_dict = self.factory.create_strength_test_plan(
            context.generation_date,
            tms,
            profile_id=context.athlete_ref.profile_id,
            observation_cutoff=context.observation_cutoff,
            running_goal=context.running_goal,
            health_metrics=context.copy_health_observations(),
            recent_runs=context.copy_running_observations(),
        )
        self._add_generation_context_metadata(plan_dict, context)
        self._add_lifecycle_metadata(plan_dict, lifecycle_metadata)
        if context.athlete_ref.profile_id is not None:
            from pete_e.domain.performance_targets import prepare_generated
            prepare_generated(plan_dict, self.dal, context.athlete_ref.profile_id)
        plan_entity = self.plan_mapper.from_dict(plan_dict)
        validate_plan_prescriptions(plan_entity)
        payload = self.plan_mapper.to_persistence_payload(plan_entity)
        plan_id = self._save_plan(
            payload,
            context=context,
            managed_profile_id=managed_profile_id,
        )
        log_utils.info(f"Successfully created and persisted strength test plan_id: {plan_id}")
        return plan_id

    def create_next_plan_for_cycle(
        self,
        *,
        start_date: date,
        context: PlanGenerationContext | None = None,
        slot_assignments: Mapping[str, StrengthSlotAssignment] | None = None,
        lifecycle_metadata: Dict[str, Any] | None = None,
        managed_strength_context: ManagedStrengthTestContext | None = None,
    ) -> int:
        """Create the next block in the macrocycle and persist it."""

        require_programming()
        log_utils.info(
            "Creating next macrocycle block via PlanService.create_next_plan_for_cycle..."
        )
        target = current_target()
        saved = self._retained_command_plan()
        if saved is not None:
            return saved
        if managed_strength_context is None and target is not None:
            evaluation = None
        elif managed_strength_context is None:
            evaluation = (
                self.strength_test_service.evaluate_latest_test_week_and_update_tms()
            )
        else:
            if context is not None:
                raise ConflictError(
                    "Managed block generation assembles a fresh profile-owned context "
                    "after strength-test evaluation.",
                    code="managed_strength_context_conflict",
                )
            evaluation = (
                self.strength_test_service.evaluate_managed_test_week_and_update_tms(
                    managed_strength_context
                )
            )
            profile_assembler = getattr(
                self.context_assembler,
                "assemble_for_profile",
                None,
            )
            if not callable(profile_assembler):
                raise ConflictError(
                    "Managed block generation requires profile-aware context assembly.",
                    code="managed_strength_context_unavailable",
                )
            try:
                context = profile_assembler(
                    generation_date=start_date,
                    profile_id=managed_strength_context.profile_id,
                )
            except ValueError as exc:
                raise ConflictError(
                    str(exc),
                    code="managed_strength_profile_conflict",
                ) from exc
        if evaluation is None:
            log_utils.info("Generating next block from the current stored training maxes.")
        elif evaluation.lifts_updated == 0:
            log_utils.info(
                "Latest strength test week has no completed AMRAP logs yet; using existing training maxes."
            )
        else:
            log_utils.info(
                "Applied "
                f"{evaluation.lifts_updated} training max update(s) from strength test plan "
                f"{evaluation.plan_id} before generating the next block."
            )
        return self.create_and_persist_531_block(
            start_date,
            context=context,
            slot_assignments=slot_assignments,
            lifecycle_metadata=lifecycle_metadata,
            managed_profile_id=(
                managed_strength_context.profile_id
                if managed_strength_context is not None
                else None
            ),
        )

    def _retained_command_plan(self):
        target = current_target()
        if target is None:
            return None
        with self.dal.pool.connection() as conn:
            saved = conn.execute("SELECT id,is_active FROM training_plans WHERE command_target_id=%s AND profile_id=%s", (target.id,target.profile_id)).fetchone()
        if saved and not saved[1]:
            raise ConflictError("Command plan has been superseded; review before new work", code="command_plan_superseded")
        return saved[0] if saved else None

    def _save_plan(
        self,
        payload: Dict[str, Any],
        *,
        context: PlanGenerationContext,
        managed_profile_id: int | None,
    ) -> int:
        target = current_target()
        if target is not None:
            if managed_profile_id is not None and managed_profile_id != target.profile_id:
                raise ConflictError("Command and managed profile disagree", code="command_profile_conflict")
            managed_profile_id = target.profile_id
        if managed_profile_id is None:
            if context.athlete_ref.profile_id is not None:
                raise ConflictError(
                    "Profile evidence requires an explicit owned generation target.",
                    code="persisted_profile_required",
                )
            return self.dal.save_full_plan(payload)
        if (
            not isinstance(managed_profile_id, int)
            or isinstance(managed_profile_id, bool)
            or managed_profile_id < 1
        ):
            raise ConflictError(
                "Managed plan generation requires a positive persisted profile ID.",
                code="persisted_profile_required",
            )
        context_profile_id = context.athlete_ref.profile_id
        if (
            not isinstance(context_profile_id, int)
            or isinstance(context_profile_id, bool)
            or context_profile_id < 1
            or context_profile_id != managed_profile_id
        ):
            raise ConflictError(
                "Managed plan ownership disagrees with the assembled athlete context.",
                code="managed_strength_profile_conflict",
            )
        saver = getattr(self.dal, "save_full_plan_for_profile", None)
        if not callable(saver):
            raise ConflictError(
                "Managed profile-owned plan persistence is unavailable.",
                code="managed_plan_persistence_unavailable",
            )
        return int(saver(managed_profile_id, payload))

    def select_strength_slot_assignments(
        self,
        template: StrengthProgrammeTemplate,
        *,
        as_of_date: date,
        profile_id: int | None = None,
    ) -> tuple[StrengthSlotAssignment, ...]:
        """Select slots through the same candidate/difficulty policy as generation."""

        target = current_target()
        return self.factory.select_strength_slot_assignments(
            template,
            as_of_date=min(as_of_date, target.local_date) if target else as_of_date,
            profile_id=profile_id,
        )

    @staticmethod
    def _add_generation_context_metadata(
        plan_dict: Dict[str, Any],
        context: PlanGenerationContext,
    ) -> None:
        """Persist source/scope facts without treating metadata as ownership."""

        metadata = plan_dict.setdefault("metadata", {})
        if not isinstance(metadata, dict):
            # Preserve the mapper's established typed failure contract.
            return

        metadata["plan_generation_context"] = {
            **context.diagnostics(),
            "scope": {
                "health_recovery": "profile_scoped_authorized_source_rows",
                "running_workouts": "profile_scoped_authorized_provider_rows",
                "strength": "scoped_external_load_window",
                "adherence": "unavailable_without_exact_comparison",
                "exercise_difficulty": "scoped_reported_completion_or_episode_prescription",
            },
        }

    @staticmethod
    def _add_lifecycle_metadata(
        plan_dict: Dict[str, Any],
        lifecycle_metadata: Dict[str, Any] | None,
    ) -> None:
        if lifecycle_metadata is None:
            return
        metadata = plan_dict.setdefault("metadata", {})
        if not isinstance(metadata, dict):
            raise ValueError("plan metadata must be a mapping")
        metadata["strength_lifecycle"] = dict(lifecycle_metadata)

    def check_target_repair_available(self, *, plan_id: int) -> None:
        """Reject unsupported repair before callers refresh assessment evidence.

        This preflight grants no write authority. The repair operation repeats it
        after any intervening sync; owned repair still needs a separate contract.
        """
        require_programming()
        owner_loader = getattr(self.dal, "get_plan_owner", None)
        owner = owner_loader(plan_id) if callable(owner_loader) else None
        if (
            not isinstance(owner, dict)
            or "profile_id" not in owner
            or owner["profile_id"] is not None
        ):
            raise ConflictError(
                "Owned target repair is unavailable; no scoped repair workflow is implemented.",
                code="owned_target_repair_unavailable",
            )

    def repair_missing_percentage_targets(
        self,
        *,
        plan_id: int,
        weeks: int,
        recalibrate_training_maxes: bool = True,
    ) -> Dict[str, Any]:
        """Repair missing percentage targets without regenerating a stored plan.

        The complete prospective plan is validated before the DAL receives a
        single bulk update, so an unrepairable row cannot leave a partial fix.
        """

        require_programming()
        if plan_id < 1 or weeks < 1:
            raise PrescriptionValidationError(
                ["plan_id and weeks must both be positive integers"]
            )

        self.check_target_repair_available(plan_id=plan_id)

        if recalibrate_training_maxes:
            self.strength_test_service.evaluate_latest_test_week_and_update_tms()

        training_maxes = self.dal.get_latest_training_maxes()
        validate_training_maxes(training_maxes)

        prospective_rows: List[Dict[str, Any]] = []
        updates: List[Dict[str, Any]] = []
        repaired_lifts: set[str] = set()

        for week_number in range(1, weeks + 1):
            for original in self.dal.get_plan_week_rows(plan_id, week_number):
                row = dict(original)
                prospective_rows.append(row)
                percent = row.get("percent_1rm")
                if percent is None or bool(row.get("is_cardio")):
                    continue

                try:
                    current_target = float(row.get("target_weight_kg"))
                except (TypeError, ValueError):
                    current_target = 0.0
                if math.isfinite(current_target) and current_target > 0:
                    continue

                try:
                    exercise_id = int(row["exercise_id"])
                    workout_id = int(row["id"])
                except (KeyError, TypeError, ValueError) as exc:
                    raise PrescriptionValidationError(
                        [
                            f"week {week_number}: percentage row is missing a valid "
                            "exercise or workout id"
                        ]
                    ) from exc

                lift_code = schedule_rules.LIFT_CODE_BY_ID.get(exercise_id)
                if lift_code is None:
                    raise PrescriptionValidationError(
                        [
                            f"week {week_number}, workout {workout_id}: cannot map "
                            f"exercise {exercise_id} to a training max"
                        ]
                    )

                target = calculate_target_weight(training_maxes[lift_code], percent)
                row["target_weight_kg"] = target
                updates.append(
                    {"workout_id": workout_id, "target_weight_kg": target}
                )
                repaired_lifts.add(lift_code)

        prospective_plan = self.plan_mapper.from_rows(
            {"start_date": None},
            prospective_rows,
        )
        validate_plan_prescriptions(prospective_plan)
        self.dal.update_workout_targets(updates)

        result = {
            "plan_id": plan_id,
            "weeks_checked": weeks,
            "workouts_updated": len(updates),
            "lifts_repaired": sorted(repaired_lifts),
        }
        log_utils.log_checkpoint(
            checkpoint="plan_target_repair",
            outcome="completed",
            correlation={"workflow": "plan_repair", "plan_id": plan_id},
            summary=result,
            tag="AUDIT",
        )
        return result
