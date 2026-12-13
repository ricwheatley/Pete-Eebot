from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from pete_e.application.collaborator_contracts import ValidationContract
from pete_e.application.exceptions import ApplicationError, ValidationError
from pete_e.domain.validation import ValidationDecision
from pete_e.infrastructure import log_utils


@dataclass(frozen=True)
class WeeklyCalibrationResult:
    message: str
    validation: ValidationDecision | None = None


class WeeklyCalibrationWorkflow:
    def __init__(self, validation_service: ValidationContract):
        self.validation_service = validation_service

    def run(
        self,
        reference_date: date,
        *,
        profile_id: int | None = None,
    ) -> WeeklyCalibrationResult:
        next_monday = reference_date + timedelta(days=(7 - reference_date.weekday()))
        correlation = {
            "workflow": "weekly_calibration",
            "reference_date": reference_date.isoformat(),
            "week_start": next_monday.isoformat(),
        }
        log_utils.log_checkpoint(
            checkpoint="weekly_calibration",
            outcome="started",
            correlation=correlation,
            summary={},
        )
        log_utils.info(
            f"Running weekly calibration for week starting {next_monday.isoformat()} "
            f"(review anchor {reference_date.isoformat()})"
        )

        try:
            assess = (
                getattr(self.validation_service, "assess_plan_for_profile", None)
                if profile_id is not None
                else getattr(self.validation_service, "assess_plan", None)
            )
            apply = getattr(self.validation_service, "apply_adjustment", None)
            if callable(assess) and callable(apply):
                decision = (
                    assess(profile_id, next_monday)
                    if profile_id is not None
                    else assess(next_monday)
                )
                validation_decision = apply(decision)
            elif profile_id is not None:
                raise ValidationError(
                    "Managed weekly calibration requires profile-aware validation.",
                    code="profile_validation_unavailable",
                )
            else:  # Compatibility for application-owned test/adaptor ports.
                validation_decision = self.validation_service.validate_and_adjust_plan(next_monday)
        except ApplicationError:
            raise
        except Exception as exc:  # pragma: no cover
            message = f"Weekly calibration failed for week starting {next_monday.isoformat()}: {exc}"
            log_utils.error(message)
            log_utils.log_checkpoint(
                checkpoint="weekly_calibration",
                outcome="failed",
                correlation=correlation,
                summary={"error": str(exc)},
                level="ERROR",
            )
            raise ValidationError(message) from exc

        log_utils.log_checkpoint(
            checkpoint="weekly_calibration",
            outcome="completed",
            correlation=correlation,
            summary={"needs_backoff": getattr(validation_decision, "needs_backoff", None)},
        )

        return WeeklyCalibrationResult(
            message=validation_decision.explanation,
            validation=validation_decision,
        )
