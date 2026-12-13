-- Explicit local reports; no attribution or deletion of historical unlocks.
ALTER TABLE training_plan_weeks ADD CONSTRAINT completion_week_plan UNIQUE (id, plan_id);
ALTER TABLE training_plan_workouts ADD CONSTRAINT completion_workout_week UNIQUE (id, week_id);

CREATE TABLE strength_completion_reports (
    id UUID PRIMARY KEY,
    profile_id BIGINT NOT NULL REFERENCES user_profiles(id) ON DELETE RESTRICT,
    plan_id INTEGER NOT NULL,
    week_id INTEGER NOT NULL,
    workout_id INTEGER NOT NULL,
    previous_id UUID,
    status TEXT NOT NULL CHECK (status IN ('completed', 'not_completed', 'unknown')),
    performed_on DATE,
    actor TEXT NOT NULL CHECK (length(btrim(actor)) > 0),
    reason TEXT NOT NULL CHECK (length(btrim(reason)) > 0),
    prescription JSONB NOT NULL CHECK (jsonb_typeof(prescription) = 'object'),
    request JSONB NOT NULL CHECK (jsonb_typeof(request) = 'object'),
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (id, profile_id, workout_id),
    CHECK ((status = 'completed') = (performed_on IS NOT NULL)),
    FOREIGN KEY (plan_id, profile_id) REFERENCES training_plans(id, profile_id),
    FOREIGN KEY (week_id, plan_id) REFERENCES training_plan_weeks(id, plan_id),
    FOREIGN KEY (workout_id, week_id) REFERENCES training_plan_workouts(id, week_id),
    FOREIGN KEY (previous_id, profile_id, workout_id)
      REFERENCES strength_completion_reports(id, profile_id, workout_id)
);
CREATE TABLE strength_completion_current (
    profile_id BIGINT NOT NULL,
    workout_id INTEGER NOT NULL,
    report_id UUID NOT NULL,
    PRIMARY KEY (profile_id, workout_id),
    FOREIGN KEY (report_id, profile_id, workout_id)
      REFERENCES strength_completion_reports(id, profile_id, workout_id)
);
CREATE TABLE strength_difficulty_grants (
    id UUID PRIMARY KEY,
    profile_id BIGINT NOT NULL,
    connection_id UUID NOT NULL,
    previous_id UUID,
    as_of_date DATE NOT NULL,
    cap SMALLINT NOT NULL CHECK (cap BETWEEN 3 AND 10),
    inputs JSONB NOT NULL CHECK (jsonb_typeof(inputs) = 'object'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (id, profile_id, connection_id),
    FOREIGN KEY (connection_id, profile_id)
      REFERENCES wger_evidence_sources(connection_id, profile_id),
    FOREIGN KEY (previous_id, profile_id, connection_id)
      REFERENCES strength_difficulty_grants(id, profile_id, connection_id)
);
CREATE TABLE strength_difficulty_current (
    profile_id BIGINT PRIMARY KEY,
    connection_id UUID NOT NULL,
    grant_id UUID,
    FOREIGN KEY (connection_id, profile_id)
      REFERENCES wger_evidence_sources(connection_id, profile_id),
    FOREIGN KEY (grant_id, profile_id, connection_id)
      REFERENCES strength_difficulty_grants(id, profile_id, connection_id)
);
CREATE FUNCTION retain_strength_decision_history() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Strength completion and difficulty history is immutable';
END;
$$;
CREATE TRIGGER strength_completion_reports_immutable BEFORE UPDATE OR DELETE ON strength_completion_reports
FOR EACH ROW EXECUTE FUNCTION retain_strength_decision_history();
CREATE TRIGGER strength_difficulty_grants_immutable BEFORE UPDATE OR DELETE ON strength_difficulty_grants
FOR EACH ROW EXECUTE FUNCTION retain_strength_decision_history();

CREATE FUNCTION validate_strength_difficulty_predecessor() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE predecessor strength_difficulty_grants;
BEGIN
    IF NEW.previous_id IS NULL THEN
        IF NEW.cap <> 3 THEN RAISE EXCEPTION 'First scoped unlock must be cap 3'; END IF;
    ELSE
        SELECT * INTO predecessor FROM strength_difficulty_grants
        WHERE id=NEW.previous_id AND profile_id=NEW.profile_id AND connection_id=NEW.connection_id;
        IF NOT FOUND OR NEW.cap <> predecessor.cap+1 OR NEW.as_of_date < predecessor.as_of_date+56 THEN
            RAISE EXCEPTION 'Invalid scoped difficulty predecessor or interval';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER strength_difficulty_predecessor BEFORE INSERT ON strength_difficulty_grants
FOR EACH ROW EXECUTE FUNCTION validate_strength_difficulty_predecessor();
