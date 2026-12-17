"""Read connection-scoped daily telemetry. No provider calls from HTTP requests."""

import csv
from functools import lru_cache
import re

from psycopg.rows import dict_row

from pete_e.package_resources import package_resource

# Never infer successful connectivity from a workout or from a shadow observation.
_STATUS = """
SELECT c.profile_id,c.connected,c.timezone_name AS zone,g.id AS grant_id,
       g.expires_at, g.fresh_seconds, i.coverage, i.omissions,
       i.observed_at AS attempted, ok.synced, ok.through,
       to_timestamp(s.updated) AS updated, to_timestamp(s.workout) AS workout,
       r.routine,r.synced_at AS routine_synced,
       CASE WHEN recent.outcome IS NOT NULL AND recent.outcome<>'agreed'
                 AND (r.synced_at IS NULL OR recent.recorded_at>r.synced_at) THEN recent.outcome
            WHEN r.synced_at IS NULL THEN 'unavailable'
            WHEN r.synced_at<now()-make_interval(secs=>g.fresh_seconds) THEN 'stale'
            ELSE 'current' END AS routine_state,
       CASE WHEN NOT c.connected THEN 'disconnected'
            WHEN g.id IS NULL THEN 'not activated'
            WHEN g.expires_at <= now() THEN 'expired'
            WHEN EXISTS (SELECT FROM jefit_trial_attempts a
                LEFT JOIN jefit_trial_results b USING(target_id,ordinal)
                JOIN profile_command_targets t ON t.id=a.target_id
                LEFT JOIN jefit_imports j ON j.target_id=a.target_id
                WHERE a.connection_id=c.id AND (b.target_id IS NULL OR
                (t.operation='jefit_capture' AND NOT (t.parameters ? 'routine') AND j.target_id IS NULL))) THEN 'interrupted'
            WHEN i.omissions && ARRAY['access','insufficient_scope','entitlement_required','forbidden_resource'] THEN 'access denied'
            WHEN i.coverage IS NULL THEN 'awaiting sync'
            WHEN i.coverage NOT IN ('empty','partial') THEN 'failed'
            WHEN ok.synced < now()-make_interval(secs=>g.fresh_seconds)
              OR ok.through < (now() AT TIME ZONE c.timezone_name)::date-2 THEN 'stale'
            WHEN i.omissions && ARRAY['missing_session','truncated','malformed','units','unsupported'] THEN 'degraded'
            ELSE 'current' END AS state
FROM provider_connections c JOIN user_profiles p ON p.id=c.profile_id AND p.is_active
LEFT JOIN LATERAL (
 SELECT g.* FROM jefit_read_grants g JOIN jefit_daily_policies pol ON pol.grant_id=g.id
 JOIN jefit_cutover_decisions d ON d.grant_id=g.id
 JOIN auth_users u ON u.id::text=g.approved_by AND u.is_active
 JOIN auth_user_roles a ON a.user_id=u.id AND a.role_name='owner'
 WHERE g.connection_id=c.id AND p.timezone=c.timezone_name
 AND g.version=(SELECT version FROM jefit_credentials WHERE connection_id=c.id
                ORDER BY sequence DESC LIMIT 1)
 AND NOT EXISTS (SELECT FROM workout_source_rollbacks WHERE profile_id=p.id)
 AND NOT EXISTS (SELECT FROM jefit_read_stops WHERE grant_id=g.id)
 ORDER BY g.approved_at DESC LIMIT 1
) g ON true
LEFT JOIN LATERAL (
 SELECT b.outcome,b.recorded_at FROM profile_command_targets t
 JOIN jefit_trial_receipts b ON b.target_id=t.id
 WHERE t.operation='jefit_capture' AND t.parameters ? 'routine'
 AND t.parameters->>'grant'=g.id::text ORDER BY b.recorded_at DESC LIMIT 1
) recent ON true
LEFT JOIN jefit_routines r ON r.grant_id=g.id AND g.expires_at>now() AND c.connected
LEFT JOIN LATERAL (SELECT * FROM jefit_daily_reads WHERE grant_id=g.id AND end_date=run_date-1 ORDER BY revision DESC LIMIT 1) i ON true
LEFT JOIN LATERAL (SELECT observed_at AS synced,end_date AS through FROM jefit_daily_reads
 WHERE grant_id=g.id AND end_date=run_date-1 AND coverage IN ('partial','empty') ORDER BY revision DESC LIMIT 1) ok ON true
LEFT JOIN LATERAL (
 SELECT max((facts->>'date')::bigint) AS workout, max((facts->>'edit_time')::bigint) AS updated
 FROM jefit_sessions s JOIN jefit_daily_reads j USING(target_id)
 WHERE j.grant_id=g.id AND j.coverage='partial' AND cardinality(s.omissions)=0
 AND NOT EXISTS (SELECT FROM jefit_daily_reads newer WHERE newer.grant_id=g.id
 AND newer.revision>j.revision AND newer.coverage IN ('partial','empty')
 AND (to_timestamp((s.facts->>'date')::bigint) AT TIME ZONE c.timezone_name)::date
 BETWEEN newer.start_date AND newer.end_date)
) s ON true
WHERE c.provider='jefit'
"""


@lru_cache(maxsize=1)
def _library():
    """Only JEFIT library entries can be shared across profiles."""
    path = package_resource("resources", "jefit_exercises.csv")
    with path.open("r", encoding="utf-8", newline="") as handle:
        return {
            row["id"]: row
            for row in csv.DictReader(handle)
            if re.fullmatch(r"d_[0-9]{12}", row["id"])
        }


def _label_exercise(exercise):
    key = exercise.get("exercise_id")
    name = str(exercise.get("name") or "").strip()
    # Original snapshots may have stored the numeric local ID as the name.
    if not name or name.isdecimal() or re.fullmatch(r"[du]_[0-9]+", name):
        name = None
    item = _library().get(key, {})
    muscle = exercise.get("muscle")
    if not muscle or muscle == "other/misc":
        muscle = item.get("muscle")
    return {
        **exercise,
        "name": name or item.get("name"),
        "muscle": muscle if muscle != "other/misc" else None,
        "kind": exercise.get("kind") or item.get("kind"),
    }


def label_routine(plan):
    """Resolve sparse imports at read time without rewriting prescriptions."""
    return {
        **plan,
        "days": [
            {**day, "exercises": [_label_exercise(e) for e in day["exercises"]]}
            for day in plan["days"]
        ],
    }


def status(pool, profile_id):
    with pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        row = cur.execute(_STATUS + " AND c.profile_id=%s", (profile_id,)).fetchone()
    if row and row.get("routine"):
        row["routine"] = label_routine(row["routine"])
    return row or {"state": "not configured"}


def fleet_status(pool):
    with pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(_STATUS).fetchall()
    if not rows:
        return False, "No active daily connection"
    states = sorted({r["state"] for r in rows})
    routines = sorted({r["routine_state"] for r in rows})
    return (
        states == ["current"] and routines == ["current"],
        "Daily reads · " + ", ".join(states) + " · Routine · " + ", ".join(routines),
    )


def archived_sets(pool, profile_id, start, end, zone):
    """Read the frozen pre-cutover partition without a client, credentials or TTL."""
    with pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(
            """
            SELECT profile_id, timezone_name AS timezone,date AS workout_date, exercise_id,session_id,connection_id::text,
                   count(*) AS sets,sum(reps) AS reps, max(weight_kg)::float AS top_weight_kg,
                   avg(rir)::float AS avg_rir,
                   CASE WHEN count(weight_kg)=count(*) THEN sum(reps*weight_kg)::float END AS volume_kg
            FROM archived_strength_sets WHERE profile_id=%s AND timezone_name=%s
              AND date BETWEEN %s AND %s
            GROUP BY profile_id,timezone_name,date,exercise_id,session_id,connection_id ORDER BY date DESC
        """,
            (profile_id, zone, start, end),
        ).fetchall()


def release_counts(cursor):
    """Use the normal status gates without returning any member or exercise details."""
    return cursor.execute(
        f"""
        SELECT count(*) AS connections,
               count(*) FILTER (WHERE state='current') AS sessions_current,
               count(*) FILTER (WHERE routine_state='current'
                   AND jsonb_typeof(routine->'days')='array'
                   AND routine->'days' <> '[]'::jsonb) AS routines_current,
               min(synced) AS oldest_sync, min(routine_synced) AS oldest_refresh
        FROM ({_STATUS}) AS feeds
        """
    ).fetchone()
