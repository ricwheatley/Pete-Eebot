"""Isolated, profile-bound Operations refresh. Only fixed outcomes leave the child."""

import json
import logging
import os
import sys
from uuid import UUID


def refresh(service, target_id, job_id, token):
    from pete_e.cli.jefit_daily import needs_review
    from pete_e.infrastructure.jefit_readiness import require

    commands = service.commands
    parent = commands.authorize_execution(target_id)
    require(parent.operation in ("jefit_sync", "sync"))
    profile = parent.profile_id
    with service.pool.connection() as conn:
        row = conn.execute(
            """SELECT d.grant_id FROM jefit_cutover_decisions d
               JOIN jefit_continuous c USING(grant_id)
               JOIN jefit_read_grants g ON g.id=d.grant_id
               WHERE d.profile_id=%s AND g.connection_id=%s""",
            (profile, parent.connections.get("jefit")),
        ).fetchone()
    if not row:
        return ["activation required", "skipped", "skipped"]

    def read(**options):
        commands.require_live_claim(target_id, job_id, token)
        commands.authorize_execution(target_id)
        return service.daily(profile, row[0], **options)

    manual = UUID(parent.id)
    sessions = read(manual=manual)
    if sessions.coverage not in ("partial", "empty"):
        reason = "rate limited" if "limit" in sessions.omissions else "unavailable"
        return [reason, "skipped", "skipped"]
    try:
        routine = "refreshed" if read(manual=manual, routine=True) else "unavailable"
    except Exception:
        routine = "unavailable"
    history = "deferred"
    if routine == "refreshed":
        try:
            older = read(backfill=True)
            if older is None:
                history = "up to date or scheduled"
            elif older.coverage in ("partial", "empty"):
                history = (
                    "review required" if needs_review(older) else "one interval read"
                )
            else:
                history = "unavailable"
        except Exception:
            history = "unavailable"
    return [
        "review required" if needs_review(sessions) else sessions.coverage,
        routine,
        history,
    ]


def main():
    import resource

    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    logging.disable(logging.CRITICAL)
    if os.geteuid() == 0 or len(sys.argv) != 1:
        sys.exit(1)
    from pete_e.infrastructure.postgres_dal import get_pool, get_database_url
    from pete_e.infrastructure.schema_migrations import inspect_database
    from pete_e.infrastructure.jefit_operations import JefitOperations

    if not inspect_database(get_database_url()).compatible:
        sys.exit(1)
    target, job, token = json.loads(sys.stdin.buffer.read(4096))
    print(json.dumps(refresh(JefitOperations(get_pool()), target, job, token)))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.exit(1)
