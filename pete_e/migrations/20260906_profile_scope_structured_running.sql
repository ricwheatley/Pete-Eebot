-- Stage 11: nullable profile ownership for structured Apple workout headers.
-- Existing rows remain NULL-owned because provider/device/activity metadata is
-- not authoritative evidence of athlete ownership.

ALTER TABLE "Workout"
    ADD COLUMN profile_id BIGINT,
    ADD CONSTRAINT fk_workout_profile
        FOREIGN KEY (profile_id) REFERENCES user_profiles(id) ON DELETE RESTRICT;

CREATE INDEX ix_workout_profile_start_time
    ON "Workout"(profile_id, start_time DESC);

COMMENT ON COLUMN "Workout".profile_id IS
    'Owning athlete profile; NULL identifies unattributed legacy Apple workout history.';

-- workout_id remains the Apple provider UUID primary key and authoritative
-- natural identity. No legacy rows are copied, backfilled, or reassigned.
