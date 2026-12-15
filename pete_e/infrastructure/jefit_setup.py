"""Local activation preview for the owner who authorized a daily grant."""

from datetime import date, timedelta
from uuid import UUID

from psycopg.rows import dict_row

from pete_e.domain.command_target import date_in_zone


def previews(pool, user):
    if not user.is_owner:
        return []
    with pool.connection() as conn, conn.transaction(), conn.cursor(
        row_factory=dict_row
    ) as cur:
        cur.execute("SET TRANSACTION READ ONLY")
        cur.execute("SET LOCAL statement_timeout = '5s'")
        rows = cur.execute(
            """
            SELECT p.id, p.slug, p.timezone, c.id AS connection, g.id AS grant_id,
                   least(dp.overlap_days,g.max_days) AS overlap_days, g.per_minute, least(60,g.max_days) AS history_days,
                   g.expires_at AT TIME ZONE p.timezone AS expires,
                   EXISTS (SELECT FROM jefit_continuous WHERE grant_id=g.id) AS ongoing,
                   attempts.unresolved, attempts.backoff,
                   f.boundary AT TIME ZONE p.timezone AS boundary,
                   d.approved_at IS NOT NULL AS active,
                   (SELECT max((performed_at AT TIME ZONE p.timezone)::date)
                      FROM archived_strength_sets WHERE profile_id=p.id) AS retained,
                   last_read.*, last_attempt.reserved_at AT TIME ZONE p.timezone AS reserved,
                   last_attempt.operation
              FROM user_profiles p
              JOIN provider_connections c ON c.profile_id=p.id AND c.provider='jefit'
              JOIN jefit_read_grants g ON g.connection_id=c.id AND g.profile_id=p.id
              JOIN jefit_daily_policies dp ON dp.grant_id=g.id AND dp.saved_policy=1
              LEFT JOIN workout_source_fences f ON f.profile_id=p.id
              LEFT JOIN jefit_cutover_decisions d ON d.grant_id=g.id
              LEFT JOIN LATERAL (
                  SELECT count(*) FILTER (WHERE r.target_id IS NULL OR
                        (t.operation='jefit_capture' AND NOT (t.parameters ? 'routine')
                         AND NOT EXISTS (SELECT FROM jefit_imports WHERE target_id=t.id))) AS unresolved,
                         bool_or(r.blocked_until>now()) AS backoff
                  FROM jefit_trial_attempts a JOIN profile_command_targets t ON t.id=a.target_id
                  LEFT JOIN jefit_trial_results r USING(target_id,ordinal)
                  WHERE a.connection_id=c.id
              ) attempts ON true
              LEFT JOIN LATERAL (
                  SELECT a.reserved_at,
                    CASE WHEN (t.parameters->>'end')::date<t.local_date-1 AND t.operation='jefit_capture' THEN 'history'
                         WHEN t.parameters ? 'routine' THEN 'routine'
                         WHEN t.operation='jefit_capture' THEN 'sessions'
                         ELSE 'trial' END AS operation
                  FROM jefit_trial_attempts a
                  JOIN profile_command_targets t ON t.id=a.target_id
                  WHERE a.connection_id=c.id ORDER BY a.reserved_at DESC LIMIT 1
              ) last_attempt ON true
              LEFT JOIN LATERAL (
                  SELECT i.start_date,i.end_date,i.coverage,i.session_count,t.local_date,
                         i.observed_at AT TIME ZONE p.timezone AS observed
                  FROM jefit_imports i JOIN profile_command_targets t ON t.id=i.target_id
                  WHERE i.connection_id=c.id AND i.end_date=t.local_date-1 AND t.parameters->>'grant'=g.id::text
                  ORDER BY i.revision DESC LIMIT 1
              ) last_read ON true
              WHERE p.is_active AND c.connected AND c.timezone_name=p.timezone
                AND g.approved_by=%s AND now() BETWEEN g.approved_at AND g.expires_at
                AND g.version=(SELECT version FROM jefit_credentials WHERE connection_id=c.id
                               ORDER BY sequence DESC LIMIT 1)
                AND NOT EXISTS (SELECT FROM jefit_read_stops WHERE grant_id=g.id)
                AND NOT EXISTS (SELECT FROM workout_source_rollbacks WHERE profile_id=p.id)
              ORDER BY p.id
        """,
            (str(user.id),),
        ).fetchall()
    for row in rows:
        today = date_in_zone(row["timezone"])
        row["today"] = today
        row["earliest"] = (
            row["retained"] + timedelta(days=1) if row["retained"] else date(1970, 1, 2)
        )
        row["latest"] = today
        row["window"] = today - timedelta(days=row["overlap_days"])
        row["blocked"] = row["unresolved"] or row["backoff"]
    return rows


def activate(pool, user, grant, first, api):
    selected = next(r for r in previews(pool, user) if r["grant_id"] == UUID(grant))
    day = date.fromisoformat(first)
    if (
        selected["blocked"]
        or not selected["earliest"] <= day <= selected["latest"]
        or (selected["boundary"] and selected["boundary"].date() != day)
    ):
        raise ValueError("Review required")
    from pete_e.domain.auth import AuthenticatedPrincipal

    api.activate_daily(
        AuthenticatedPrincipal.for_user(user),
        selected["id"],
        selected["connection"],
        selected["grant_id"],
        day,
    )
