-- Stage 4: profile-owned strength evidence for managed programme episodes.
-- Existing rows remain the deterministic null-profile legacy history.

ALTER TABLE training_max
    ADD COLUMN profile_id BIGINT
        CONSTRAINT fk_training_max_profile
        REFERENCES user_profiles(id) ON DELETE CASCADE;

ALTER TABLE strength_test_result
    ADD COLUMN profile_id BIGINT
        CONSTRAINT fk_strength_test_result_profile
        REFERENCES user_profiles(id) ON DELETE CASCADE;

ALTER TABLE training_max
    DROP CONSTRAINT training_max_lift_code_measured_at_key;

CREATE UNIQUE INDEX ux_training_max_profile_lift_measured_at
    ON training_max(profile_id, lift_code, measured_at)
    WHERE profile_id IS NOT NULL;

CREATE UNIQUE INDEX ux_training_max_legacy_lift_measured_at
    ON training_max(lift_code, measured_at)
    WHERE profile_id IS NULL;

COMMENT ON COLUMN training_max.profile_id IS
    'Owning athlete profile; NULL identifies legacy global training-max history.';
COMMENT ON COLUMN strength_test_result.profile_id IS
    'Owning athlete profile; NULL identifies legacy global strength-test evidence.';
