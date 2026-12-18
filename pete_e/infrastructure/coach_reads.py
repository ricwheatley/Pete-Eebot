"""Small, profile-only projections not supplied by the existing health/plan readers."""

from psycopg.rows import dict_row

from pete_e.infrastructure.apple_push import receipt_overview


def syncs(pool, profile_id):
    with pool.connection() as conn:
        feeds = {
            row["feed"]: (row["state"], row["accepted_at"], row["latest_day"], row["records"])
            for row in receipt_overview(conn, profile_id)
            if row["direct"] and row["id"] == profile_id
        }
        # Do not turn a disconnected or superseded source into live telemetry.
        row = (
            conn.cursor(row_factory=dict_row)
            .execute(
                """
            SELECT i.status,i.observed_at FROM wger_evidence_imports i
            JOIN provider_connections c ON c.id=i.connection_id
            JOIN user_profiles p ON p.id=c.profile_id AND p.timezone=c.timezone_name
            WHERE c.profile_id=%s AND c.provider='wger' AND c.connected AND c.legacy_default
              AND i.complete AND i.status IN ('available','partial','empty')
              AND NOT EXISTS (SELECT FROM workout_source_fences s WHERE s.profile_id=c.profile_id)
            ORDER BY i.observed_at DESC LIMIT 1
            """,
                (profile_id,),
            )
            .fetchone()
        )
        if row:
            feeds["wger"] = (row["status"], row["observed_at"])
        return feeds


def nutrition_days(pool, profile_id, start, end):
    """Preserve optional nutrient nulls and include the latest logged day even after a gap."""
    with pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(
            """
            SELECT local_date AS date, count(*) AS meals_logged, max(eaten_at) AS last_meal,
                   max(greatest(created_at,updated_at)) AS last_logged, sum(protein_g) AS protein_g,
                   sum(carbs_g) AS carbs_g, sum(fat_g) AS fat_g,
                   sum(calories_est) AS calories_est,
                   CASE WHEN count(fiber_g)=count(*) THEN sum(fiber_g) END AS fiber_g,
                   CASE WHEN count(alcohol_g)=count(*) THEN sum(alcohol_g) END AS alcohol_g
            FROM nutrition_log
            WHERE profile_id=%(owner)s AND deleted_at IS NULL AND local_date <= %(end)s
              AND (local_date >= %(start)s OR local_date=(
                SELECT max(local_date) FROM nutrition_log
                WHERE profile_id=%(owner)s AND deleted_at IS NULL AND local_date <= %(end)s))
            GROUP BY local_date ORDER BY local_date
            """,
            {"owner": profile_id, "start": start, "end": end},
        ).fetchall()


def reported_strength(pool, profile_id, start, end):
    """Only current operator assertions with the exact reviewed prescription.

    Mirror StrengthCompletionRepository._prescription without taking its write locks.
    No actor, free-text reason, provider join or inference from exercise/date equality.
    """
    with pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(
            """
            SELECT p.start_date + (week.week_number-1)*7 + w.day_of_week-1 AS scheduled,
                   r.performed_on, r.status, e.name, w.sets, w.reps, w.target_weight_kg
            FROM strength_completion_current c
            JOIN strength_completion_reports r
              ON (r.id,r.profile_id,r.workout_id)=(c.report_id,c.profile_id,c.workout_id)
            JOIN training_plan_workouts w ON w.id=r.workout_id
            JOIN training_plan_weeks week ON week.id=w.week_id
            JOIN training_plans p ON p.id=week.plan_id AND p.profile_id=c.profile_id
            JOIN user_profiles athlete ON athlete.id=p.profile_id AND athlete.is_active
            JOIN wger_exercise e ON e.id=w.exercise_id
            WHERE c.profile_id=%(owner)s AND NOT w.is_cardio
              AND p.start_date + (week.week_number-1)*7 + w.day_of_week-1 BETWEEN %(start)s AND %(end)s
              AND r.prescription=jsonb_build_object(
                'workout',to_jsonb(w),'plan_id',p.id,'profile_id',p.profile_id,
                'start_date',p.start_date,'week_number',week.week_number,
                'exercise_uuid',e.uuid,'timezone',athlete.timezone)
            ORDER BY scheduled, w.id
            """,
            {"owner": profile_id, "start": start, "end": end},
        ).fetchall()


def other_workouts(pool, profile_id, zone, start, end):
    """Separate wearable observations, excluding running (Pete's running reader)
    and strength (the source fence). Apple workout UUIDs are unique in storage.
    """
    with pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(
            """
            SELECT (w.start_time AT TIME ZONE 'UTC' AT TIME ZONE %(zone)s)::date AS date,
                   w.start_time AT TIME ZONE 'UTC' AS start, t.name AS activity,
                   w.duration_sec AS seconds
            FROM "Workout" w JOIN "WorkoutType" t ON w.type_id=t.type_id
            WHERE w.profile_id=%(owner)s
              AND (w.start_time AT TIME ZONE 'UTC' AT TIME ZONE %(zone)s)::date
                  BETWEEN %(start)s AND %(end)s
              AND w.end_time <= now() AT TIME ZONE 'UTC'
              AND lower(t.name) !~ '(run|jog|strength|weight.?lifting|resistance)'
            ORDER BY w.start_time DESC, w.workout_id
            """,
            {"owner": profile_id, "zone": zone, "start": start, "end": end},
        ).fetchall()


def evidence(conn, profile_id, zone, status, now):
    from pete_e.infrastructure.jefit_dashboard import label_routine

    with conn.cursor(row_factory=dict_row) as cur:
        events = cur.execute(
            """
            SELECT document, recorded FROM coach_approvals
            WHERE profile_id=%s AND zone=%s AND recorded<=%s ORDER BY sequence
        """,
            (profile_id, zone, now),
        ).fetchall()
        revisions = []
        if status.get("routine_synced") and status.get("zone") == zone:
            revisions = cur.execute(
                """
                SELECT revision, effective, grant_id, routine FROM coach_prescriptions
                WHERE profile_id=%s AND zone=%s AND grant_id=%s AND captured<=%s
                ORDER BY effective, revision
            """,
                (profile_id, zone, status["grant_id"], min(now, status["routine_synced"])),
            ).fetchall()
            for r in revisions:
                if r["routine"]:
                    r["routine"] = label_routine(r["routine"])
        return revisions, [dict(**r["document"], recorded=r["recorded"]) for r in events]
