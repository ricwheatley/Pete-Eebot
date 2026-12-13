"""Strength-test evaluation helpers used to refresh training maxes."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Iterable, Mapping

from pete_e.application.exceptions import ConflictError
from pete_e.domain import schedule_rules
from pete_e.domain.provider_connection import ConnectionUnavailable
from pete_e.infrastructure import log_utils
from pete_e.infrastructure.postgres_dal import PostgresDal
from pete_e.utils.coercion import coerce_date, coerce_float, coerce_int

AMRAP_EPLEY_SOURCE = "AMRAP_EPLEY"
MAX_REASONABLE_AMRAP_REPS = 20


@dataclass(frozen=True)
class StrengthTestEvaluationResult:
    """Summary of a completed strength-test recalibration pass."""

    plan_id: int
    week_number: int
    week_start: date
    week_end: date
    lifts_updated: int
    profile_id: int | None = None
    evidence_status: str = "legacy_unverified"


@dataclass(frozen=True, slots=True)
class ManagedStrengthTestContext:
    """Authoritative managed-episode identity required for evidence evaluation."""

    profile_id: int
    episode_id: int
    assessment_stage_id: int
    assessment_plan_id: int

    def __post_init__(self) -> None:
        for field_name in (
            "profile_id",
            "episode_id",
            "assessment_stage_id",
            "assessment_plan_id",
        ):
            value = getattr(self, field_name)
            if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                raise ValueError(
                    f"managed strength-test context requires a persisted {field_name}"
                )


@dataclass(frozen=True)
class _LoggedSet:
    test_date: date
    reps: int
    weight_kg: float
    e1rm_kg: float
    input_import_id: object = None
    input_remote_id: int | None = None
    """Represent LoggedSet."""


class StrengthTestService:
    """Convert logged AMRAP strength-test results into new training maxes."""

    def __init__(self, dal: PostgresDal):
        self.dal = dal
        """Initialize this object."""

    def evaluate_latest_test_week_and_update_tms(
        self,
    ) -> StrengthTestEvaluationResult | None:
        """Evaluate the latest test week, if available, and upsert training maxes."""

        required_methods = (
            "get_latest_test_week",
            "get_plan_week_rows",
            "load_lift_log",
            "insert_strength_test_result",
            "upsert_training_max",
        )
        missing_methods = [
            name
            for name in required_methods
            if not callable(getattr(self.dal, name, None))
        ]
        if missing_methods:
            log_utils.warn(
                "Strength-test recalibration skipped because the DAL is missing: "
                + ", ".join(sorted(missing_methods))
            )
            return None

        latest_test_week = self.dal.get_latest_test_week()
        if not latest_test_week:
            log_utils.info(
                "No strength test week found; leaving training maxes unchanged."
            )
            return None

        return self._evaluate_test_week(latest_test_week, profile_id=None)

    def evaluate_managed_test_week_and_update_tms(
        self,
        context: ManagedStrengthTestContext,
    ) -> StrengthTestEvaluationResult:
        """Evaluate only the assessment authoritatively linked to one episode."""

        required_methods = (
            "get_strength_assessment_plan_context",
            "get_plan_week_rows",
            "wger_evidence_for_plan",
            "persist_managed_strength_assessment",
        )
        missing_methods = [
            name
            for name in required_methods
            if not callable(getattr(self.dal, name, None))
        ]
        if missing_methods:
            raise ConflictError(
                "Managed strength-test evaluation is unavailable because the DAL is "
                "missing: " + ", ".join(sorted(missing_methods)),
                code="managed_strength_evidence_unavailable",
            )

        plan_context = self.dal.get_strength_assessment_plan_context(
            context.assessment_plan_id
        )
        self._validate_managed_plan_context(plan_context, expected=context)
        week_start = coerce_date(plan_context.get("start_date"))
        if week_start is None:
            raise ValueError("Managed assessment has no start date")
        try:
            with self.dal.wger_evidence_for_plan(
                context.assessment_plan_id,
                exercise_ids=list(schedule_rules.TEST_WEEK_LIFT_ORDER),
                start_date=week_start,
                end_date=week_start + timedelta(days=6),
            ) as evidence:
                if evidence.binding.profile_id != context.profile_id:
                    raise ConnectionUnavailable("Assessment evidence owner mismatch")
                # Revalidate persisted stage/episode linkage while plan/source are leased.
                plan_context = self.dal.get_strength_assessment_plan_context(
                    context.assessment_plan_id
                )
                self._validate_managed_plan_context(plan_context, expected=context)
                if coerce_date(plan_context.get("start_date")) != week_start:
                    raise ConnectionUnavailable(
                        "Assessment window changed during evidence selection"
                    )
                return self._evaluate_test_week(
                    plan_context, profile_id=context.profile_id, evidence=evidence
                )
        except (ConnectionUnavailable, ValueError) as exc:
            raise ConflictError(
                "Managed strength evidence is unavailable: " + str(exc),
                code="managed_strength_evidence_unavailable",
            ) from exc

    @staticmethod
    def _validate_managed_plan_context(
        plan_context: Mapping[str, Any] | None,
        *,
        expected: ManagedStrengthTestContext,
    ) -> None:
        if not plan_context:
            raise ConflictError(
                f"Assessment plan {expected.assessment_plan_id} does not exist.",
                code="strength_assessment_plan_not_found",
            )

        stage_id = coerce_int(plan_context.get("stage_id"))
        episode_id = coerce_int(plan_context.get("episode_id"))
        plan_profile_id = coerce_int(plan_context.get("plan_profile_id"))
        episode_profile_id = coerce_int(plan_context.get("episode_profile_id"))
        if stage_id is None or episode_id is None or episode_profile_id is None:
            raise ConflictError(
                f"Plan {expected.assessment_plan_id} is not authoritatively linked "
                "to a managed strength assessment stage.",
                code="strength_assessment_plan_unlinked",
            )
        if episode_profile_id != expected.profile_id:
            raise ConflictError(
                f"Assessment plan {expected.assessment_plan_id} belongs to profile "
                f"{episode_profile_id}, not profile {expected.profile_id}.",
                code="strength_assessment_profile_conflict",
            )
        if plan_profile_id != expected.profile_id:
            raise ConflictError(
                f"Assessment plan {expected.assessment_plan_id} is not owned by "
                f"profile {expected.profile_id}.",
                code="strength_assessment_plan_owner_conflict",
            )
        if (
            episode_id != expected.episode_id
            or stage_id != expected.assessment_stage_id
        ):
            raise ConflictError(
                f"Assessment plan {expected.assessment_plan_id} is linked to a "
                "different strength episode or stage.",
                code="strength_assessment_stage_conflict",
            )
        if (
            str(plan_context.get("stage_kind")) != "assessment"
            or coerce_int(plan_context.get("stage_ordinal")) != 0
        ):
            raise ConflictError(
                f"Plan {expected.assessment_plan_id} is not linked to an assessment stage.",
                code="strength_assessment_stage_required",
            )
        if str(plan_context.get("episode_status")) != "active":
            raise ConflictError(
                f"Strength episode {expected.episode_id} is not active.",
                code="strength_evidence_episode_state_conflict",
            )
        if str(plan_context.get("stage_status")) not in {"active", "completed"}:
            raise ConflictError(
                f"Assessment stage {expected.assessment_stage_id} is not active or completed.",
                code="strength_evidence_stage_state_conflict",
            )
        if (
            coerce_int(plan_context.get("plan_id")) != expected.assessment_plan_id
            or coerce_int(plan_context.get("weeks")) != 1
            or coerce_int(plan_context.get("persisted_week_count")) != 1
            or coerce_int(plan_context.get("week_number")) != 1
            or plan_context.get("is_test") is not True
        ):
            raise ConflictError(
                f"Plan {expected.assessment_plan_id} is not a valid one-week strength test.",
                code="strength_assessment_plan_not_test_week",
            )

    def _evaluate_test_week(
        self,
        test_week: Mapping[str, Any],
        *,
        profile_id: int | None,
        evidence=None,
    ) -> StrengthTestEvaluationResult:
        plan_id = coerce_int(test_week.get("plan_id"))
        week_number = coerce_int(test_week.get("week_number")) or 1
        plan_start = coerce_date(test_week.get("start_date"))
        if plan_id is None or plan_start is None:
            description = "Managed" if profile_id is not None else "Latest"
            raise ValueError(
                f"{description} strength test week is missing plan metadata."
            )

        week_start = plan_start + timedelta(days=(week_number - 1) * 7)
        week_end = week_start + timedelta(days=6)

        plan_rows = self.dal.get_plan_week_rows(plan_id, week_number)
        planned_test_dates = self._planned_test_dates(plan_rows, week_start)
        logs_by_exercise = (
            evidence.lift_history()
            if evidence is not None
            else self.dal.load_lift_log(
                list(schedule_rules.TEST_WEEK_LIFT_ORDER),
                start_date=week_start,
                end_date=week_end,
            )
        )

        results = []
        lifts_updated = 0
        for exercise_id in schedule_rules.TEST_WEEK_LIFT_ORDER:
            planned_date = planned_test_dates.get(exercise_id)
            candidate = self._best_logged_set(
                logs_by_exercise.get(str(exercise_id), []),
                planned_test_date=planned_date,
            )
            if candidate is None:
                continue

            lift_code = schedule_rules.LIFT_CODE_BY_ID.get(exercise_id)
            if not lift_code:
                continue

            tm_kg = self._round_to_2p5(candidate.e1rm_kg * 0.90)
            result_values = {
                "plan_id": plan_id,
                "week_number": week_number,
                "lift_code": lift_code,
                "test_date": candidate.test_date,
                "test_reps": candidate.reps,
                "test_weight_kg": candidate.weight_kg,
                "e1rm_kg": round(candidate.e1rm_kg, 1),
                "tm_kg": tm_kg,
            }
            try:
                if profile_id is None:
                    self.dal.insert_strength_test_result(**result_values)
                    self.dal.upsert_training_max(
                        lift_code=lift_code,
                        tm_kg=tm_kg,
                        measured_at=week_end,
                        source=AMRAP_EPLEY_SOURCE,
                    )
                else:
                    results.append(
                        {
                            **result_values,
                            "input_import_id": candidate.input_import_id,
                            "input_remote_id": candidate.input_remote_id,
                        }
                    )
            except ValueError as exc:
                raise ConflictError(
                    "Strength evidence ownership conflicts with persisted evidence.",
                    code="strength_evidence_ownership_conflict",
                ) from exc
            lifts_updated += 1

        if profile_id is not None:
            self.dal.persist_managed_strength_assessment(
                evidence,
                plan_id=plan_id,
                week_number=week_number,
                results=results,
            )
        log_utils.info(
            "Strength-test recalibration finished for "
            f"plan {plan_id}, week {week_number}: updated {lifts_updated} lift(s)."
        )
        return StrengthTestEvaluationResult(
            plan_id=plan_id,
            week_number=week_number,
            week_start=week_start,
            week_end=week_end,
            lifts_updated=lifts_updated,
            profile_id=profile_id,
            evidence_status=evidence.status
            if evidence is not None
            else "legacy_unverified",
        )

    def _planned_test_dates(
        self,
        rows: Iterable[Mapping[str, Any]],
        week_start: date,
    ) -> dict[int, date]:
        planned: dict[int, date] = {}
        for row in rows:
            exercise_id = coerce_int(row.get("exercise_id"))
            day_of_week = coerce_int(row.get("day_of_week"))
            if (
                exercise_id not in schedule_rules.TEST_WEEK_LIFT_ORDER
                or day_of_week is None
            ):
                continue
            planned[exercise_id] = week_start + timedelta(days=day_of_week - 1)
        return planned
        """Perform planned test dates."""

    def _best_logged_set(
        self,
        rows: Iterable[Mapping[str, Any]],
        *,
        planned_test_date: date | None,
    ) -> _LoggedSet | None:
        candidates: list[_LoggedSet] = []
        for row in rows:
            logged_set = self._row_to_logged_set(row)
            if logged_set is not None:
                candidates.append(logged_set)

        if not candidates:
            return None

        if planned_test_date is not None:
            exact_day_candidates = [
                candidate
                for candidate in candidates
                if candidate.test_date == planned_test_date
            ]
            if exact_day_candidates:
                candidates = exact_day_candidates

        return max(
            candidates, key=lambda item: (item.e1rm_kg, item.weight_kg, item.reps)
        )
        """Perform best logged set."""

    def _row_to_logged_set(self, row: Mapping[str, Any]) -> _LoggedSet | None:
        test_date = coerce_date(row.get("date"))
        reps = coerce_int(row.get("reps"))
        weight_kg = coerce_float(row.get("weight_kg"))
        if test_date is None or reps is None or weight_kg is None:
            return None
        if reps < 1 or reps > MAX_REASONABLE_AMRAP_REPS or weight_kg <= 0:
            return None
        return _LoggedSet(
            test_date=test_date,
            reps=reps,
            weight_kg=weight_kg,
            e1rm_kg=self._e1rm_epley(weight_kg, reps),
            input_import_id=row.get("import_id"),
            input_remote_id=row.get("remote_id"),
        )
        """Perform row to logged set."""

    @staticmethod
    def _round_to_2p5(value: float) -> float:
        return round(value / 2.5) * 2.5
        """Perform round to 2p5."""

    @staticmethod
    def _e1rm_epley(weight_kg: float, reps: int) -> float:
        return weight_kg * (1.0 + reps / 30.0)
        """Perform e1rm epley."""
