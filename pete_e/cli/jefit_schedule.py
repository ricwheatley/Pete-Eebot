"""Dispatch isolated daily reads for explicitly activated profiles only."""

import logging
import os
import subprocess
import sys


def due_grants(pool, routine, *, now=None):
    """Cron runs hourly. The profile clock selects the single morning slot."""
    with pool.connection() as conn:
        return conn.execute(
            """
            SELECT g.profile_id, g.id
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
              AND to_char(coalesce(%s::timestamptz,now()) AT TIME ZONE p.timezone,'HH24:MI')=%s
            ORDER BY g.profile_id
            """,
            (now, "05:05" if routine else "05:00"),
        ).fetchall()


def dispatch(pool, routine):
    failures = 0
    for profile, grant in due_grants(pool, routine):
        args = [
            sys.executable,
            "-m",
            "pete_e.cli.jefit_daily",
            str(profile),
            str(grant),
        ]
        if routine:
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
    if os.geteuid() == 0 or sys.argv[1:] not in ([], ["--routine"]):
        sys.exit("Run as the service user with optional --routine.")
    from pete_e.infrastructure.postgres_dal import get_pool

    dispatch(get_pool(), bool(sys.argv[1:]))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.exit("JEFIT schedule unavailable. Check database and schema.")
