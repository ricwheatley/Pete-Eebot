-- No seed, runtime setter or activation. Only disposable rehearsals populate this.
CREATE TABLE workout_source_fences (
    profile_id bigint PRIMARY KEY REFERENCES user_profiles(id),
    boundary timestamptz NOT NULL CHECK (isfinite(boundary)),
    source_zone text NOT NULL CHECK (length(source_zone) > 0)
);
CREATE TABLE workout_source_rollbacks (
    profile_id bigint PRIMARY KEY REFERENCES workout_source_fences(profile_id)
);
CREATE TRIGGER retain_workout_fence BEFORE UPDATE OR DELETE ON workout_source_fences
    FOR EACH ROW EXECUTE FUNCTION retain_profile_command_identity();
CREATE TRIGGER retain_workout_rollback BEFORE UPDATE OR DELETE ON workout_source_rollbacks
    FOR EACH ROW EXECUTE FUNCTION retain_profile_command_identity();
