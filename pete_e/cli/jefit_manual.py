"""Isolated, profile-bound Operations refresh. Only fixed outcomes leave the child."""

import json
import logging
import os
import sys
import time
from uuid import UUID


class ReadBlocked(Exception):
    """Do not spend another slot or bypass provider backoff."""


def refresh(service, target_id, job_id, token):
    from pete_e.cli.jefit_daily import needs_review
    from pete_e.infrastructure.jefit_readiness import require
    from pete_e.infrastructure.jefit_trial_ledger import TrialLedger

    commands = service.commands
    parent = commands.authorize_execution(target_id)
    require(parent.operation in ("jefit_sync", "sync"))
    profile = parent.profile_id
    with service.pool.connection() as conn:
        row = conn.execute(
            """SELECT d.grant_id, g.connection_id, g.per_minute FROM jefit_cutover_decisions d
               JOIN jefit_continuous c USING(grant_id)
               JOIN jefit_read_grants g ON g.id=d.grant_id
               WHERE d.profile_id=%s AND g.connection_id=%s""",
            (profile, parent.connections.get("jefit")),
        ).fetchone()
    if not row:
        return ["activation required", "skipped", "skipped"]

    grant, connection, limit = row

    def read(**options):
        # Sleep without a source lease, an open transaction or a profile lock.
        # Another worker might consume a slot while we wait. Fail closed if so.
        for attempt in range(2):
            commands.require_live_claim(target_id, job_id, token)
            commands.authorize_execution(target_id)
            with service.pool.connection() as conn:
                delay = TrialLedger.request_delay(conn, connection, limit)
            if delay == 0:
                return service.daily(profile, grant, **options)
            if delay is None or not 0 < delay <= 61 or attempt:
                raise ReadBlocked
            time.sleep(delay)

    manual = UUID(parent.id)
    try:
        sessions = read(manual=manual)
    except ReadBlocked:
        return ["blocked or rate limited", "skipped", "skipped"]
    if sessions.coverage not in ("partial", "empty"):
        reason = "rate limited" if "limit" in sessions.omissions else "unavailable"
        return [reason, "skipped", "skipped"]
    try:
        routine = read(manual=manual, routine=True, detailed=True)
    except ReadBlocked:
        routine = "blocked or rate limited"
    except Exception:
        routine = "unavailable"
    history = "deferred"
    # A rejected plan or a response we cannot parse does not invalidate
    # the successful session read. An uncertain send or throttle still blocks.
    if routine in ("refreshed", "unexpected response", "access denied"):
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
        except ReadBlocked:
            history = "blocked or rate limited"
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
