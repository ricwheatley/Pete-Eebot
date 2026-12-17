"""Aggregate owner evidence. No provider requests, payloads or personal records."""

from psycopg.rows import dict_row

from pete_e.application.retired_programming import RETIRED_OPERATIONS
from pete_e.infrastructure import jefit_dashboard

# Mirror command_phase's cutover/policy decision. Freshness is a separate
# projection. A fence on its own never establishes JEFIT availability.
_DEPENDENCIES = """
WITH active AS (
 SELECT p.id, t.id AS plan,
        CASE WHEN f.profile_id IS NULL THEN 'unfenced'
             WHEN r.profile_id IS NOT NULL THEN 'rollback'
             WHEN p.timezone=f.source_zone AND EXISTS (
                SELECT FROM jefit_cutover_decisions d
                JOIN jefit_daily_policies pol USING(grant_id)
                WHERE d.profile_id=p.id) THEN 'jefit'
             ELSE 'offline' END AS phase
 FROM user_profiles p
 LEFT JOIN workout_source_fences f ON f.profile_id=p.id
 LEFT JOIN workout_source_rollbacks r ON r.profile_id=p.id
 LEFT JOIN training_plans t ON t.profile_id=p.id AND t.is_active
 WHERE p.is_active
)
SELECT count(*) AS profiles,
 count(*) FILTER (WHERE phase='unfenced') AS unfenced,
 count(*) FILTER (WHERE phase='unfenced' AND plan IS NOT NULL) AS relying,
 count(*) FILTER (WHERE phase='jefit') AS jefit,
 count(*) FILTER (WHERE phase='rollback') AS rollback,
 count(*) FILTER (WHERE phase='offline') AS offline,
 count(*) FILTER (WHERE phase<>'unfenced' AND plan IS NOT NULL) AS retained,
 (SELECT count(*) FROM training_plans WHERE is_active AND profile_id IS NULL) AS unowned,
 (SELECT count(*) FROM training_plans t JOIN user_profiles p ON p.id=t.profile_id
    WHERE t.is_active AND NOT p.is_active) AS inactive,
 (SELECT count(plan_id) FROM training_retirements) AS retired_plans,
 (SELECT count(episode_id) FROM training_retirements) AS retired_episodes,
 (SELECT count(*) FROM training_cycle WHERE active) AS global_cycles,
 (SELECT count(*) FROM strength_programme_episodes WHERE status='active') AS episodes,
 (SELECT count(*) FROM application_operation_locks) AS locks,
 (SELECT count(*) FROM wger_export_intents WHERE phase NOT IN ('complete','aborted')) AS exports,
 (SELECT count(*) FROM wger_export_operations WHERE state='pending') AS export_operations,
 (SELECT count(*) FROM application_jobs WHERE status IN ('pending','queued','running')) AS open_jobs,
 (SELECT count(*) FROM profile_command_targets t WHERE replace(t.operation,'-','_')=ANY(%s)
    AND NOT EXISTS (SELECT FROM application_jobs j
        WHERE j.command_target_id=t.id AND j.status='succeeded')) AS unresolved,
 (SELECT count(*) FROM profile_command_deliveries WHERE status='pending') AS pending_chunks
FROM active
"""

_JOBS = """
WITH activity AS (
 SELECT j.id, j.operation, j.status, j.created_at, j.updated_at,
        count(*) FILTER (WHERE j.status IN ('failed','timeout','abandoned')
            AND j.updated_at >= now()-interval '7 days') OVER (PARTITION BY j.operation) AS failures
 FROM application_jobs j LEFT JOIN profile_command_targets t ON t.id=j.command_target_id
 WHERE j.operation='deploy' OR (t.actor_key='machine:profile-scheduler'
     AND j.operation IN ('sync','daily','message_resend'))
)
SELECT DISTINCT ON (operation) operation, status, updated_at, failures
FROM activity ORDER BY operation, created_at DESC, updated_at DESC, id DESC
"""


def summary(pool):
    with pool.connection(timeout=2) as conn, conn.transaction(), conn.cursor(
        row_factory=dict_row
    ) as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        cur.execute("SET LOCAL TIME ZONE 'UTC'")
        cur.execute("SET LOCAL statement_timeout = '2s'")
        dependencies = cur.execute(_DEPENDENCIES, (sorted(RETIRED_OPERATIONS),)).fetchone()
        jobs = cur.execute(_JOBS).fetchall()
        try:
            with conn.transaction():
                feeds = jefit_dashboard.release_counts(cur)
        except Exception:
            # A provider projection failure should not hide queued work.
            feeds = None
        return dict(
            dependencies=dependencies,
            jobs={j["operation"]: j for j in jobs},
            feeds=feeds,
        )
