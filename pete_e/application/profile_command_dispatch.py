"""Rebuild supported operations from durable, validated command inputs."""

from datetime import date

from pete_e.domain.workout_switch import fenced


def execute_saved(target):
    """Reconstruct only supported commands from retained inputs; never accept shell text."""
    p = target.parameters
    if target.operation == "generate_plan":
        from pete_e.application.plan_generation import PlanGenerationService

        return PlanGenerationService().run(
            date.fromisoformat(p["start_date"]), dry_run=p["dry_run"]
        )
    from pete_e.application.orchestrator import Orchestrator
    from pete_e.application.sync import (
        run_sync_with_retries,
        run_withings_only_with_retries,
    )
    from pete_e.application.apple_dropbox_ingest import run_apple_health_ingest
    from pete_e.application.wger_week_replacement import run_wger_week_replacement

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
    if target.operation == "wger_week_replace":
        return run_wger_week_replacement(
            week_start=date.fromisoformat(p["week_start"]), profile_id=target.profile_id
        )
    orchestrator = Orchestrator()
    try:
        if target.operation == "sunday_review":
            return orchestrator.run_end_to_end_week(reference_date=target.local_date)
        if target.operation == "daily" and p.get("reply_recipient"):
            result = orchestrator.run_end_to_end_day(days=p["days"])
            if not result.ingest_success or (
                result.summary_attempted and not result.summary_sent
            ):
                raise RuntimeError(
                    "Daily command failed; inspect scoped source/delivery results"
                )
            return result
        if target.operation == "plan":
            return orchestrator.generate_and_deploy_next_plan(
                start_date=date.fromisoformat(p["start_date"])
                if p.get("start_date")
                else target.local_date,
                weeks=p.get("weeks", 4),
            )
        if target.operation == "lets_begin":
            result = orchestrator.generate_strength_test_week(
                start_date=date.fromisoformat(p["start_date"])
                if p.get("start_date")
                else None
            )
            if (
                result
                and p.get("reply_recipient")
                and not orchestrator.send_telegram_message(
                    "Strength test week scheduled"
                )
            ):
                raise RuntimeError("Confirmation was not delivered")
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
                send=not fenced() and target.operation in {"morning_report_send", "daily"},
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
