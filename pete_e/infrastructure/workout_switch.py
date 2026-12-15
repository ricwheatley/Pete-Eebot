"""Read the retained phase under the caller's transaction and profile barrier."""

from pete_e.application.exceptions import ConflictError
from pete_e.domain.workout_switch import WorkoutSwitch


def load_switch(cur, profile_id):
    cur.execute(
        """SELECT f.*, r.profile_id IS NOT NULL AS rolled_back
           FROM workout_source_fences f LEFT JOIN workout_source_rollbacks r USING(profile_id)
           WHERE f.profile_id=%s""",
        (profile_id,),
    )
    row = cur.fetchone()
    return WorkoutSwitch(**row) if row else None


def command_phase(cur, profile_id, zone, operation, parameters):
    switch = load_switch(cur, profile_id)
    if not switch:
        return None
    allowed = {
        "daily",
        "sync",
        "sunday_review",
        "jefit_sync",
        "withings_sync",
        "withings-sync",
        "apple_ingest",
        "ingest-apple",
        "morning-report",
        "morning_report_preview",
    }
    active = not switch.rolled_back and cur.execute(
        """SELECT 1 FROM jefit_cutover_decisions d JOIN jefit_daily_policies p USING(grant_id)
           WHERE d.profile_id=%s""",(profile_id,)
    ).fetchone()
    if active:
        allowed.update({"message","message_preview","message_resend","morning_report_send","startup","refresh-withings"})
    if not switch.rolled_back:
        allowed.update({"jefit_evidence_offline", "jefit_capture"})
    if (
        operation not in allowed
        or (not active and parameters.get("reply_recipient"))
        or (not active and "--send" in parameters.get("cli_arguments", []))
        or zone != switch.source_zone
    ):
        raise ConflictError(
            "Unavailable for this workout source", code="workout_fenced"
        )
    if operation == "jefit_capture":
        return "capture:" + switch.first_day.isoformat()
    # Validate the instant even for commands which don't load history.
    return (
        "rollback:" if switch.rolled_back else "jefit:" if active else "offline:"
    ) + switch.first_day.isoformat()
