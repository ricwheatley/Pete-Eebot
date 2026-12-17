"""Retired command identities. A weekly message of type 'plan' is still a read."""

from pete_e.application.exceptions import ConflictError

RETIRED_OPERATIONS = frozenset(
    {
        "plan",
        "generate_plan",
        "run_pete_plan_async",
        "lets_begin",
        "strength_assessment",
        "strength_test_week",
        "adjust_plan",
        "plan_adjustment",
        "repair_plan_targets",
        "replace_plan",
        "replace_wger_week",
        "wger_week_replace",
        "sunday_review",
        "run_sunday_review",
        "weekly_calibration",
        "manual_calibration",
        "cycle_rollover",
    }
)
RETIRED_MESSAGE = "Pete training programming is retired. Use JEFIT to manage training."


def retired(operation: str) -> bool:
    return operation.replace("-", "_") in RETIRED_OPERATIONS


def retired_error() -> ConflictError:
    return ConflictError(RETIRED_MESSAGE, code="programming_retired")


def require_supported_operation(operation: str) -> None:
    if retired(operation):
        raise retired_error()
