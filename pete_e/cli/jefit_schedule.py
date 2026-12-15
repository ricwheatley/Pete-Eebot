"""Dispatch isolated daily reads for explicitly activated profiles only."""

import logging
import os
import subprocess
import sys
from datetime import datetime, timezone
from zoneinfo import ZoneInfo


def _due(instant, zone, routine, backfill):
    local = instant.astimezone(ZoneInfo(zone))
    if local.fold:  # Ignore the repeated hour when clocks go back.
        return False
    if backfill:
        return local.hour >= 1 and local.minute == 10
    # Round-trip the first 01:00 through UTC. A skipped UK hour becomes 02:00.
    target = local.replace(hour=1, minute=5 if routine else 0, fold=0)
    return local == target.astimezone(timezone.utc).astimezone(local.tzinfo)


def due_grants(pool, routine, *, now=None, backfill=False):
    """Daily sessions and routine run once. History uses hourly slots after the morning read."""
    instant = now or datetime.now(timezone.utc)
    with pool.connection() as conn:
        rows = conn.execute(
            """
            SELECT g.profile_id, g.id, p.timezone
            FROM jefit_read_grants g
            JOIN jefit_daily_policies policy ON policy.grant_id=g.id
            JOIN jefit_cutover_decisions d ON d.grant_id=g.id AND d.profile_id=g.profile_id
            JOIN workout_source_fences f ON f.profile_id=g.profile_id
            JOIN user_profiles p ON p.id=g.profile_id AND p.is_active
            JOIN provider_connections c ON c.id=g.connection_id AND c.connected
              AND c.profile_id=p.id AND c.provider='jefit'
            JOIN auth_users u ON u.id::text=g.approved_by AND u.is_active
            JOIN auth_user_roles a ON a.user_id=u.id AND a.role_name='owner'
            WHERE p.timezone=c.timezone_name AND f.source_zone=p.timezone
              AND now() BETWEEN g.approved_at AND g.expires_at
              AND g.version=(SELECT version FROM jefit_credentials WHERE connection_id=c.id
                             ORDER BY sequence DESC LIMIT 1)
              AND NOT EXISTS (SELECT FROM workout_source_rollbacks WHERE profile_id=p.id)
              AND NOT EXISTS (SELECT FROM jefit_read_stops WHERE grant_id=g.id)
              AND (NOT %s OR EXISTS (SELECT FROM jefit_continuous WHERE grant_id=g.id))
            ORDER BY g.profile_id
            """,
            (backfill,),
        ).fetchall()
    return [
        (profile, grant)
        for profile, grant, zone in rows
        if _due(instant, zone, routine, backfill)
    ]


def dispatch(pool, routine, backfill=False):
    failures = 0
    grants = (
        due_grants(pool, False, backfill=True)
        if backfill
        else due_grants(pool, routine)
    )
    for profile, grant in grants:
        args = [
            sys.executable,
            "-m",
            "pete_e.cli.jefit_daily",
            str(profile),
            str(grant),
        ]
        if backfill:
            args.append("--backfill")
        elif routine:
            args.append("--routine")
        result = subprocess.run(args, stdin=subprocess.DEVNULL, check=False)
        failures += int(result.returncode != 0)
    if failures:
        sys.exit(
            f"JEFIT scheduled read failed for {failures} profile(s). Check the ledger."
        )


def main():
    import resource

    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    logging.disable(logging.CRITICAL)
    if os.geteuid() == 0 or sys.argv[1:] not in ([], ["--routine"], ["--backfill"]):
        sys.exit("Run as the service user with optional --routine or --backfill.")
    from pete_e.infrastructure.postgres_dal import get_pool

    dispatch(get_pool(), sys.argv[1:] == ["--routine"], sys.argv[1:] == ["--backfill"])


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.exit("JEFIT schedule unavailable. Check database and schema.")
