#!/usr/bin/env python3
"""CLI entrypoint for generating a plan and exporting it to wger."""

import argparse
import datetime as dt

from pete_e.application.profile_commands import (
    local_principal,
    prepare_command,
    run_target,
)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Create a 4-week plan and export week 1 to wger",
    )
    parser.add_argument(
        "--start-date",
        required=True,
        help="Monday date for the plan start, e.g. 2025-10-27",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Prepare export but do not send to wger",
    )
    parser.add_argument("--profile-id", type=int)
    parser.add_argument("--request-key")
    args = parser.parse_args()

    start_date = dt.date.fromisoformat(args.start_date)
    target = prepare_command(
        principal=local_principal(),
        operation="generate_plan",
        parameters={"start_date": start_date.isoformat(), "dry_run": args.dry_run},
        profile_id=args.profile_id,
        request_key=args.request_key,
    )
    print(f"Command target: {target.id}; profile: {target.profile_id}")
    run_target(target)
    """Perform main."""


if __name__ == "__main__":
    main()
