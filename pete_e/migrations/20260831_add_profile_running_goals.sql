-- Stage 2: profile-scoped ownership for the current transitional RunningGoal.
-- No settings values are copied here; installations without a row continue to
-- use the application-level legacy settings fallback.

CREATE TABLE IF NOT EXISTS profile_running_goals (
    profile_id BIGINT PRIMARY KEY
        REFERENCES user_profiles(id) ON DELETE CASCADE,
    target_race TEXT,
    race_date DATE,
    target_time TEXT,
    weight_loss_target_kg DOUBLE PRECISION,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

COMMENT ON TABLE profile_running_goals IS
    'One complete transitional RunningGoal per coached-person profile; not the final goal portfolio or athlete model.';

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pete_user') THEN
        GRANT ALL PRIVILEGES ON TABLE profile_running_goals TO pete_user;
    END IF;
END $$;
