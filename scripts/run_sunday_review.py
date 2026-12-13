#!/usr/bin/env python3
# scripts/run_sunday_review.py
"""Executes the main Sunday review, handling weekly calibration and cycle rollover."""

from pete_e.application.orchestrator import Orchestrator
from pete_e.infrastructure import log_utils


def main() -> None:
    """Runs the weekly end-to-end automation."""
    from pete_e.application.profile_commands import inherited_target_scope
    from pete_e.domain.command_target import current_target
    from pete_e.application.profile_commands import (
        local_principal,
        prepare_command,
        run_target,
    )

    with inherited_target_scope():
        if current_target() is None:
            import argparse

            parser = argparse.ArgumentParser(description="Run one owned weekly review")
            parser.add_argument("--profile-id", type=int)
            parser.add_argument("--request-key")
            args = parser.parse_args()
            target = prepare_command(
                principal=local_principal(),
                operation="sunday_review",
                parameters={},
                profile_id=args.profile_id,
                request_key=args.request_key,
            )
            print(f"Command target: {target.id}; profile: {target.profile_id}")
            run_target(target)
            return
        return _run_review()


def _run_review():
    log_utils.info("Starting Sunday review via script...")
    orchestrator: Orchestrator | None = None
    try:
        orchestrator = Orchestrator()
        result = orchestrator.run_end_to_end_week()
        log_utils.info(f"Sunday review complete. Result: {result}")
    except Exception as exc:
        log_utils.error(f"Sunday review script failed: {exc}", exc_info=True)
        raise
    finally:
        if orchestrator is not None:
            orchestrator.close()  # Ensure DB pool is closed


if __name__ == "__main__":
    main()
