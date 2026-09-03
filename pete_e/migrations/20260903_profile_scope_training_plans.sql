-- Stage 5: profile-owned compatibility plans for managed strength episodes.
-- NULL ownership remains the deterministic legacy/global compatibility lane.

ALTER TABLE training_plans
    ADD COLUMN profile_id BIGINT;

ALTER TABLE training_plans
    ADD CONSTRAINT fk_training_plans_profile
    FOREIGN KEY (profile_id)
    REFERENCES user_profiles(id) ON DELETE CASCADE;

-- A profile delete cascades through both the episode/stage branch and the
-- plan/child branch.  Deferred NO ACTION still rejects an independent delete
-- of a linked plan, while allowing both branches to disappear at commit.
ALTER TABLE strength_episode_stages
    DROP CONSTRAINT strength_episode_stages_generated_training_plan_id_fkey;

ALTER TABLE strength_episode_stages
    ADD CONSTRAINT strength_episode_stages_generated_training_plan_id_fkey
    FOREIGN KEY (generated_training_plan_id)
    REFERENCES training_plans(id)
    ON DELETE NO ACTION
    DEFERRABLE INITIALLY DEFERRED;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM strength_episode_stages AS stage
        JOIN strength_programme_episodes AS episode
          ON episode.id = stage.episode_id
        JOIN training_plans AS plan
          ON plan.id = stage.generated_training_plan_id
        WHERE plan.profile_id IS NOT NULL
          AND plan.profile_id <> episode.profile_id
    ) THEN
        RAISE EXCEPTION
            'linked strength stage and training plan ownership disagree';
    END IF;

    IF EXISTS (
        SELECT stage.generated_training_plan_id
        FROM strength_episode_stages AS stage
        JOIN strength_programme_episodes AS episode
          ON episode.id = stage.episode_id
        WHERE stage.generated_training_plan_id IS NOT NULL
        GROUP BY stage.generated_training_plan_id
        HAVING count(DISTINCT episode.profile_id) > 1
    ) THEN
        RAISE EXCEPTION
            'training plan has conflicting authoritative episode owners';
    END IF;
END $$;

UPDATE training_plans AS plan
SET profile_id = episode.profile_id
FROM strength_episode_stages AS stage
JOIN strength_programme_episodes AS episode
  ON episode.id = stage.episode_id
WHERE stage.generated_training_plan_id = plan.id;

DROP INDEX ux_training_plans_single_active;

CREATE UNIQUE INDEX ux_training_plans_one_active_profile
    ON training_plans(profile_id)
    WHERE is_active = true AND profile_id IS NOT NULL;

CREATE UNIQUE INDEX ux_training_plans_one_active_legacy
    ON training_plans(is_active)
    WHERE is_active = true AND profile_id IS NULL;

CREATE INDEX ix_training_plans_profile_start_date
    ON training_plans(profile_id, start_date DESC, id DESC);

COMMENT ON COLUMN training_plans.profile_id IS
    'Owning athlete profile; NULL identifies the legacy global compatibility lane.';

DROP FUNCTION IF EXISTS sp_plan_for_day(DATE);

CREATE FUNCTION sp_plan_for_day(p_date DATE)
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
          AND profile_id IS NULL
        ORDER BY id DESC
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

CREATE FUNCTION sp_plan_for_day(p_date DATE, p_profile_id BIGINT)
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

DROP FUNCTION IF EXISTS sp_plan_for_week(DATE);

CREATE FUNCTION sp_plan_for_week(p_start_date DATE)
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
          AND profile_id IS NULL
        ORDER BY id DESC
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

CREATE FUNCTION sp_plan_for_week(p_start_date DATE, p_profile_id BIGINT)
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

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pete_user') THEN
        GRANT EXECUTE ON FUNCTION sp_plan_for_day(DATE) TO pete_user;
        GRANT EXECUTE ON FUNCTION sp_plan_for_day(DATE, BIGINT) TO pete_user;
        GRANT EXECUTE ON FUNCTION sp_plan_for_week(DATE) TO pete_user;
        GRANT EXECUTE ON FUNCTION sp_plan_for_week(DATE, BIGINT) TO pete_user;
    END IF;
END $$;
