"""Standalone Linux timer entry point. Never run in a shared worker."""

import logging
import os
import sys
from uuid import UUID


def needs_review(result):
    return bool(
        set(result.omissions)
        - {
            "data_only_unverified",
            "cache_unverified",
            "hidden_logs_possible",
            "coverage_unverified",
            "completion_unverified",
            "units_unverified",
            "revision_uncertain",
        }
    )


def main():
    import resource

    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    logging.disable(logging.CRITICAL)
    if (
        os.geteuid() == 0
        or len(sys.argv) < 3
        or sys.argv[3:] not in ([], ["--routine"], ["--backfill"])
    ):
        sys.exit(
            "Run as the service user with PROFILE_ID DAILY_GRANT_UUID [--routine|--backfill]."
        )
    profile, grant = int(sys.argv[1]), UUID(sys.argv[2])
    from pete_e.infrastructure.jefit_operations import JefitOperations
    from pete_e.infrastructure.postgres_dal import get_database_url, get_pool
    from pete_e.infrastructure.schema_migrations import inspect_database

    if not inspect_database(get_database_url()).compatible:
        sys.exit("Database upgrade required.")
    service = JefitOperations(get_pool())
    if sys.argv[3:] == ["--routine"]:
        if not service.daily(profile, grant, routine=True):
            sys.exit("Routine read unavailable. Inspect the ledger privately.")
        print("JEFIT current routine refreshed.")
        return
    result = service.daily(profile, grant, backfill=sys.argv[3:] == ["--backfill"])
    if result is None:
        return
    if result.coverage == "unavailable":
        sys.exit("Daily read unavailable. Inspect the ledger privately.")
    print("Daily observation retained", result.revision, result.coverage)
    if needs_review(result):
        sys.exit(
            "Observation needs private review. Check for missing or disputed work."
        )


if __name__ == "__main__":
    try:
        main()
    except (Exception, KeyboardInterrupt):
        sys.exit("Daily read stopped. Inspect the ledger before any further action.")
