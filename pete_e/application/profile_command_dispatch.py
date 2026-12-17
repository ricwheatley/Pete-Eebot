"""Rebuild supported operations from durable, validated command inputs."""

from datetime import date

from pete_e.application.retired_programming import require_supported_operation
from pete_e.domain.workout_switch import reporting_allowed


def execute_saved(target):
    """Reconstruct only supported commands from retained inputs; never accept shell text."""
    require_supported_operation(target.operation)
    p = target.parameters
    from pete_e.application.orchestrator import Orchestrator
    from pete_e.application.sync import (
        run_sync_with_retries,
        run_withings_only_with_retries,
    )
    from pete_e.application.apple_dropbox_ingest import run_apple_health_ingest

    if target.operation == "daily" and not p.get("reply_recipient"):
        synced = run_sync_with_retries(days=p["days"], retries=p["retries"])
        if not synced.success:
            return synced
    if target.operation == "sync":
        return run_sync_with_retries(days=p.get("days", 7), retries=p.get("retries", 3))
    if target.operation == "withings_sync":
        return run_withings_only_with_retries(
            days=p.get("days", 7), retries=p.get("retries", 3)
        )
    if target.operation == "apple_ingest":
        return run_apple_health_ingest()
    orchestrator = Orchestrator()
    try:
        if target.operation == "daily" and p.get("reply_recipient"):
            result = orchestrator.run_end_to_end_day(days=p["days"])
            if not result.ingest_success or (
                result.summary_attempted and not result.summary_sent
            ):
                raise RuntimeError(
                    "Daily command failed; inspect scoped source/delivery results"
                )
            return result
        if target.operation in {
            "morning_report_preview",
            "morning_report_send",
            "daily",
        }:
            from pete_e.application.composition import provide_morning_report_operation

            return provide_morning_report_operation(
                summary_builder=orchestrator,
                telegram_client=orchestrator.telegram_client,
            ).execute(
                target_date=date.fromisoformat(p["target_date"])
                if p.get("target_date")
                else None,
                send=reporting_allowed() and target.operation in {"morning_report_send", "daily"},
            )
        if target.operation in {"message_preview", "message_resend"}:
            from pete_e.application.composition import provide_message_preview_service
            from pete_e.application.message_preview import MessageType

            preview = provide_message_preview_service(
                summary_builder=orchestrator,
                trainer_builder=orchestrator,
                weekly_builder=orchestrator.weekly_plan_message_builder,
            )
            text = preview.preview(MessageType(p.get("message_type", "plan"))).message
            if target.operation == "message_resend":
                from pete_e.domain.command_target import delivery_slot

                with delivery_slot(p.get("message_type", "plan")):
                    if not orchestrator.send_telegram_message(text):
                        raise RuntimeError("Message was not delivered")
            return text
        raise ValueError("Command has no supported retry dispatcher")
    finally:
        orchestrator.close()
