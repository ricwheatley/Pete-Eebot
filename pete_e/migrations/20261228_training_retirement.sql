-- One transaction under the schema runner. Keep reads available during the
-- snapshot. A writer that cannot drain promptly must fail the upgrade safely.
SET LOCAL lock_timeout = '5s';
LOCK TABLE training_plans, strength_test_result, strength_programme_episodes, strength_episode_stages,
    user_profiles, auth_users, auth_user_roles, provider_connections,
    workout_source_rollbacks, jefit_credentials, jefit_read_stops,
    wger_export_intents, wger_export_operations IN SHARE MODE;

-- The retained decision identifies the approver, credential and source fence.
-- Never infer ownership from plan metadata, a default profile or a global cycle.
CREATE TABLE training_retirements (
    profile_id bigint PRIMARY KEY,
    grant_id uuid NOT NULL REFERENCES jefit_cutover_decisions(grant_id),
    retired_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    plan_id integer UNIQUE,
    was_active boolean,
    episode_id bigint UNIQUE REFERENCES strength_programme_episodes(id),
    episode_status text,
    episode_updated_at timestamptz,
    stage_id bigint UNIQUE REFERENCES strength_episode_stages(id),
    stage_status text,
    stage_updated_at timestamptz,
    FOREIGN KEY (grant_id, profile_id) REFERENCES jefit_read_grants(id, profile_id),
    FOREIGN KEY (plan_id, profile_id) REFERENCES training_plans(id, profile_id),
    CHECK (plan_id IS NOT NULL OR episode_id IS NOT NULL),
    CHECK ((plan_id IS NULL AND was_active IS NULL)
        OR (plan_id IS NOT NULL AND was_active IS TRUE)),
    CHECK (num_nonnulls(episode_id, episode_status, episode_updated_at) IN (0,3)
        AND episode_status IS NOT DISTINCT FROM CASE WHEN episode_id IS NOT NULL THEN 'active' END),
    CHECK (num_nonnulls(stage_id, stage_status, stage_updated_at) IN (0,3)
        AND stage_status IS NOT DISTINCT FROM CASE WHEN stage_id IS NOT NULL THEN 'active' END),
    CHECK (stage_id IS NULL OR episode_id IS NOT NULL)
);

CREATE FUNCTION retain_training_retirement() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Training retirement evidence is immutable';
END $$;
CREATE TRIGGER keep_training_retirement BEFORE UPDATE OR DELETE ON training_retirements
FOR EACH ROW EXECUTE FUNCTION retain_training_retirement();

-- Match the current daily authority. A shadow grant, stale credential, rollback
-- or provisional fence cannot authorize this conversion. Exclude competing grants.
WITH authorized AS (
    SELECT p.id, g.id AS grant_id, count(*) OVER (PARTITION BY p.id) AS candidates
    FROM user_profiles p
    JOIN workout_source_fences f ON f.profile_id=p.id AND f.source_zone=p.timezone
    JOIN jefit_cutover_decisions d ON d.profile_id=p.id
    JOIN jefit_daily_policies dp ON dp.grant_id=d.grant_id
    JOIN jefit_read_grants g ON g.id=d.grant_id AND g.approved_by=d.approved_by
    JOIN auth_users u ON u.id::text=g.approved_by AND u.is_active
    JOIN auth_user_roles a ON a.user_id=u.id AND a.role_name='owner'
    JOIN provider_connections c ON c.id=g.connection_id AND c.connected
        AND c.profile_id=p.id AND c.timezone_name=p.timezone
    WHERE p.is_active AND f.boundary <= now()
      AND CASE WHEN EXISTS (SELECT FROM pg_timezone_names WHERE name=f.source_zone)
               THEN (f.boundary AT TIME ZONE f.source_zone)::time = time '00:00'
               ELSE false END
      AND d.approved_at <= now() AND g.approved_at <= now() AND now() < g.expires_at
      AND g.version=(SELECT version FROM jefit_credentials WHERE connection_id=c.id
                     ORDER BY sequence DESC LIMIT 1)
      AND NOT EXISTS (SELECT FROM workout_source_rollbacks WHERE profile_id=p.id)
      AND NOT EXISTS (SELECT FROM jefit_read_stops WHERE grant_id=g.id)
), conflicts AS (
    -- Deferred stage links and predecessor links alone do not enforce a common
    -- owner. Exclude BOTH sides of an inconsistent link, including NULL plans.
    SELECT e.profile_id AS owner, t.profile_id AS other
    FROM strength_programme_episodes e
    JOIN strength_episode_stages s ON s.episode_id=e.id
    LEFT JOIN training_plans t ON t.id=s.generated_training_plan_id
    WHERE (s.generated_training_plan_id IS NOT NULL AND t.profile_id IS DISTINCT FROM e.profile_id)
       OR (s.status='active' AND (e.status<>'active' OR t.is_active IS NOT TRUE))
       OR (t.is_active AND s.status<>'active')
    UNION ALL
    SELECT a.profile_id, t.profile_id
    FROM strength_test_result a JOIN training_plans t ON t.id=a.plan_id
    WHERE a.profile_id IS NOT NULL AND a.profile_id IS DISTINCT FROM t.profile_id
    UNION ALL
    SELECT e.profile_id, prior.profile_id
    FROM strength_programme_episodes e
    JOIN strength_programme_episodes prior ON prior.id=e.predecessor_episode_id
    WHERE prior.profile_id<>e.profile_id
)
INSERT INTO training_retirements
    (profile_id, grant_id, plan_id, was_active, episode_id, episode_status,
     episode_updated_at, stage_id, stage_status, stage_updated_at)
SELECT p.id, p.grant_id, t.id, t.is_active, e.id, e.status, e.updated_at,
       s.id, s.status, s.updated_at
FROM authorized p
LEFT JOIN training_plans t ON t.profile_id=p.id AND t.is_active
LEFT JOIN strength_programme_episodes e ON e.profile_id=p.id AND e.status='active'
LEFT JOIN strength_episode_stages s ON s.episode_id=e.id AND s.status='active'
WHERE p.candidates=1 AND (t.id IS NOT NULL OR e.id IS NOT NULL)
  AND NOT EXISTS (SELECT FROM conflicts WHERE p.id IN (owner, other))
  AND NOT EXISTS (
      SELECT FROM wger_export_intents i
      WHERE i.profile_id=p.id AND (i.phase NOT IN ('complete','aborted') OR EXISTS (
          SELECT FROM wger_export_operations o WHERE o.intent_id=i.id AND o.state='pending')))
  AND NOT EXISTS (SELECT FROM profile_command_deliveries
                  WHERE profile_id=p.id AND status='pending')
  AND NOT EXISTS (
      SELECT FROM profile_command_targets q JOIN application_jobs j ON j.command_target_id=q.id
      WHERE q.profile_id=p.id AND j.status IN ('pending','queued','running'));

-- Cancel only live state. Pending and completed stages retain their original
-- status, as do all transition records, timestamps of completion and plan links.
UPDATE strength_episode_stages s SET status='cancelled', updated_at=r.retired_at
FROM training_retirements r WHERE s.id=r.stage_id AND s.episode_id=r.episode_id;
UPDATE strength_programme_episodes e SET status='cancelled', updated_at=r.retired_at
FROM training_retirements r WHERE e.id=r.episode_id AND e.profile_id=r.profile_id;
UPDATE training_plans t SET is_active=false
FROM training_retirements r WHERE t.id=r.plan_id AND t.profile_id=r.profile_id;

DO $$
BEGIN
    IF EXISTS (
        SELECT FROM training_retirements r
        LEFT JOIN training_plans t ON t.id=r.plan_id
        LEFT JOIN strength_programme_episodes e ON e.id=r.episode_id
        LEFT JOIN strength_episode_stages s ON s.id=r.stage_id
        WHERE (r.plan_id IS NOT NULL AND t.is_active IS DISTINCT FROM false)
           OR (r.episode_id IS NOT NULL AND e.status IS DISTINCT FROM 'cancelled')
           OR (r.stage_id IS NOT NULL AND s.status IS DISTINCT FROM 'cancelled')
    ) THEN RAISE EXCEPTION 'Incomplete training retirement'; END IF;
END $$;

-- Preserve both compatibility signatures and the single-argument global
-- readers. A fenced profile must never fall through to an unowned plan.
CREATE OR REPLACE FUNCTION sp_plan_for_day(p_date DATE, p_profile_id BIGINT)
RETURNS TABLE (
    workout_date DATE,
    scheduled_time TIME,
    exercise_name TEXT,
    sets INT,
    reps INT,
    target_weight_kg NUMERIC,
    programmed_difficulty INT
) LANGUAGE sql AS $$
    WITH selected_plan AS (
        SELECT id
        FROM training_plans
        WHERE is_active = true
          AND NOT EXISTS (SELECT FROM workout_source_fences WHERE profile_id=p_profile_id)
          AND (profile_id = p_profile_id OR profile_id IS NULL)
        ORDER BY (profile_id = p_profile_id) DESC NULLS LAST, id DESC
        LIMIT 1
    )
    SELECT p_date::date AS workout_date,
           tpw.scheduled_time,
           COALESCE(tpw.details->>'display_name', NULLIF(tpw.comment, ''), e.name, 'Planned session') AS exercise_name,
           tpw.sets,
           tpw.reps,
           tpw.target_weight_kg,
           tpw.programmed_difficulty::int
    FROM selected_plan selected
    JOIN training_plans tp ON tp.id = selected.id
    JOIN training_plan_weeks tw ON tw.plan_id = tp.id
    JOIN training_plan_workouts tpw ON tpw.week_id = tw.id
    LEFT JOIN wger_exercise e ON tpw.exercise_id = e.id
    WHERE tp.start_date <= p_date
      AND (tp.start_date + ((tw.week_number + 1) * 7)) > p_date
      AND tpw.day_of_week = extract(isodow from p_date);
$$;
CREATE OR REPLACE FUNCTION sp_plan_for_week(p_start_date DATE, p_profile_id BIGINT)
RETURNS TABLE (
    workout_date DATE,
    day_of_week INT,
    scheduled_time TIME,
    exercise_name TEXT,
    sets INT,
    reps INT,
    target_weight_kg NUMERIC,
    programmed_difficulty INT
) LANGUAGE sql AS $$
    WITH selected_plan AS (
        SELECT id
        FROM training_plans
        WHERE is_active = true
          AND NOT EXISTS (SELECT FROM workout_source_fences WHERE profile_id=p_profile_id)
          AND (profile_id = p_profile_id OR profile_id IS NULL)
        ORDER BY (profile_id = p_profile_id) DESC NULLS LAST, id DESC
        LIMIT 1
    )
    SELECT (p_start_date + (tpw.day_of_week - 1))::date AS workout_date,
           tpw.day_of_week,
           tpw.scheduled_time,
           COALESCE(tpw.details->>'display_name', NULLIF(tpw.comment, ''), e.name, 'Planned session') AS exercise_name,
           tpw.sets,
           tpw.reps,
           tpw.target_weight_kg,
           tpw.programmed_difficulty::int
    FROM selected_plan selected
    JOIN training_plans tp ON tp.id = selected.id
    JOIN training_plan_weeks tw ON tw.plan_id = tp.id
    JOIN training_plan_workouts tpw ON tpw.week_id = tw.id
    LEFT JOIN wger_exercise e ON tpw.exercise_id = e.id
    WHERE tp.start_date <= p_start_date
      AND (tp.start_date + ((tw.week_number + 1) * 7)) > p_start_date
    ORDER BY
        tpw.day_of_week,
        COALESCE((tpw.details ->> 'sequence_order')::int, CASE WHEN tpw.is_cardio THEN 15 ELSE 20 END),
        tpw.scheduled_time;
$$;
