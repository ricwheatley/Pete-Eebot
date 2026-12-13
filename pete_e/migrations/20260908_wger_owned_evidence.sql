-- Retain legacy logs and derived values without attributing their observations.
CREATE TABLE wger_evidence_installations (
    installation_id UUID PRIMARY KEY,
    server_url TEXT NOT NULL UNIQUE,
    UNIQUE (installation_id, server_url)
);
CREATE TABLE wger_evidence_sources (
    connection_id UUID PRIMARY KEY,
    provider TEXT NOT NULL DEFAULT 'wger' CHECK (provider = 'wger'),
    profile_id BIGINT NOT NULL,
    installation_id UUID NOT NULL,
    server_url TEXT NOT NULL,
    account_id TEXT NOT NULL,
    UNIQUE (connection_id, profile_id),
    UNIQUE (connection_id, installation_id),
    FOREIGN KEY (installation_id, server_url)
      REFERENCES wger_evidence_installations(installation_id, server_url),
    FOREIGN KEY (connection_id, provider, profile_id, installation_id, server_url, account_id)
      REFERENCES provider_connections(id, provider, profile_id, installation_id, server_url, account_id)
);
CREATE TABLE wger_evidence_keys (
    installation_id UUID NOT NULL,
    resource_type TEXT NOT NULL CHECK (resource_type IN ('workoutlog', 'workoutsession')),
    remote_id BIGINT NOT NULL CHECK (remote_id > 0),
    connection_id UUID NOT NULL,
    PRIMARY KEY (installation_id, resource_type, remote_id),
    UNIQUE (connection_id, resource_type, remote_id),
    FOREIGN KEY (connection_id, installation_id)
      REFERENCES wger_evidence_sources(connection_id, installation_id)
);
CREATE TABLE wger_evidence_imports (
    id UUID PRIMARY KEY,
    connection_id UUID NOT NULL REFERENCES wger_evidence_sources(connection_id),
    start_date DATE NOT NULL,
    end_date DATE NOT NULL CHECK (end_date >= start_date),
    observed_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    status TEXT NOT NULL CHECK (status IN ('available', 'partial', 'empty', 'unsupported', 'unavailable')),
    complete BOOLEAN NOT NULL,
    raw_logs JSONB NOT NULL CHECK (jsonb_typeof(raw_logs) = 'array'),
    omissions JSONB NOT NULL CHECK (jsonb_typeof(omissions) = 'array'),
    UNIQUE (id, connection_id),
    CHECK (complete OR status = 'unavailable')
);
CREATE TABLE wger_evidence_rows (
    import_id UUID NOT NULL,
    connection_id UUID NOT NULL,
    remote_id BIGINT NOT NULL,
    resource_type TEXT NOT NULL DEFAULT 'workoutlog' CHECK (resource_type = 'workoutlog'),
    session_id BIGINT,
    session_type TEXT NOT NULL DEFAULT 'workoutsession' CHECK (session_type = 'workoutsession'),
    date DATE NOT NULL,
    performed_at TIMESTAMPTZ NOT NULL,
    exercise_id INTEGER NOT NULL CHECK (exercise_id > 0),
    exercise_uuid UUID,
    set_number INTEGER,
    reps INTEGER,
    weight_kg NUMERIC,
    rir NUMERIC,
    omission_reason TEXT CHECK (omission_reason IN ('time_unsupported', 'distance_unsupported',
      'repetitions_missing', 'repetitions_nonpositive')),
    PRIMARY KEY (import_id, remote_id),
    UNIQUE (import_id, connection_id, remote_id),
    FOREIGN KEY (import_id, connection_id) REFERENCES wger_evidence_imports(id, connection_id),
    FOREIGN KEY (connection_id, resource_type, remote_id)
      REFERENCES wger_evidence_keys(connection_id, resource_type, remote_id),
    FOREIGN KEY (connection_id, session_type, session_id)
      REFERENCES wger_evidence_keys(connection_id, resource_type, remote_id),
    CHECK ((omission_reason IS NULL AND exercise_uuid IS NOT NULL AND reps IS NOT NULL AND reps > 0 AND set_number IS NOT NULL AND set_number > 0)
        OR (omission_reason IS NOT NULL AND reps IS NULL AND set_number IS NULL)),
    CHECK (weight_kg IS NULL OR (weight_kg >= 0 AND weight_kg < 'Infinity'::numeric)),
    CHECK (rir IS NULL OR rir BETWEEN 0 AND 10)
);
CREATE TABLE wger_evidence_current (
    connection_id UUID NOT NULL,
    remote_id BIGINT NOT NULL,
    import_id UUID NOT NULL,
    PRIMARY KEY (connection_id, remote_id),
    FOREIGN KEY (import_id, connection_id, remote_id)
      REFERENCES wger_evidence_rows(import_id, connection_id, remote_id)
);
CREATE TABLE wger_evidence_days (
    connection_id UUID NOT NULL,
    date DATE NOT NULL,
    import_id UUID NOT NULL,
    invalidated BOOLEAN NOT NULL DEFAULT false,
    PRIMARY KEY (connection_id, date),
    FOREIGN KEY (import_id, connection_id) REFERENCES wger_evidence_imports(id, connection_id)
);
CREATE TABLE wger_strength_assessments (
    id UUID PRIMARY KEY,
    connection_id UUID NOT NULL,
    profile_id BIGINT NOT NULL,
    plan_id INTEGER NOT NULL,
    week_number INTEGER NOT NULL,
    evidence JSONB NOT NULL,
    results JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (id, connection_id),
    UNIQUE (id, profile_id),
    UNIQUE (id, profile_id, plan_id),
    FOREIGN KEY (connection_id, profile_id) REFERENCES wger_evidence_sources(connection_id, profile_id),
    FOREIGN KEY (plan_id, profile_id) REFERENCES training_plans(id, profile_id)
);
CREATE TABLE wger_strength_assessment_inputs (
    assessment_id UUID NOT NULL,
    connection_id UUID NOT NULL,
    import_id UUID NOT NULL,
    remote_id BIGINT NOT NULL,
    lift_code TEXT NOT NULL,
    PRIMARY KEY (assessment_id, lift_code),
    FOREIGN KEY (assessment_id, connection_id) REFERENCES wger_strength_assessments(id, connection_id),
    FOREIGN KEY (import_id, connection_id, remote_id)
      REFERENCES wger_evidence_rows(import_id, connection_id, remote_id)
);
ALTER TABLE strength_test_result ADD COLUMN source_assessment_id UUID,
    ADD FOREIGN KEY (source_assessment_id, profile_id, plan_id)
      REFERENCES wger_strength_assessments(id, profile_id, plan_id),
    ADD CHECK (source_assessment_id IS NULL OR profile_id IS NOT NULL);
ALTER TABLE training_max ADD COLUMN source_assessment_id UUID,
    ADD FOREIGN KEY (source_assessment_id, profile_id)
      REFERENCES wger_strength_assessments(id, profile_id),
    ADD CHECK (source_assessment_id IS NULL OR profile_id IS NOT NULL);

-- Preserve exact original rows even if a later authorized recomputation replaces
-- the operational result/TM key. No source string, plan or default is attribution.
CREATE TABLE strength_evidence_quarantine (
    resource_type TEXT NOT NULL,
    row_id BIGINT NOT NULL,
    original_row JSONB NOT NULL,
    reason TEXT NOT NULL DEFAULT 'pre14_source_provenance_unproven',
    PRIMARY KEY (resource_type, row_id)
);
INSERT INTO strength_evidence_quarantine (resource_type, row_id, original_row)
 SELECT 'strength_test_result', id, to_jsonb(r) FROM strength_test_result r WHERE profile_id IS NOT NULL;
INSERT INTO strength_evidence_quarantine (resource_type, row_id, original_row)
 SELECT 'training_max', id, to_jsonb(t) FROM training_max t WHERE profile_id IS NOT NULL;

CREATE FUNCTION protect_wger_evidence_history() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Wger evidence provenance is immutable and retained';
END;
$$;
CREATE TRIGGER wger_evidence_installations_immutable BEFORE UPDATE OR DELETE ON wger_evidence_installations
 FOR EACH ROW EXECUTE FUNCTION protect_wger_evidence_history();
CREATE TRIGGER wger_evidence_sources_immutable BEFORE UPDATE OR DELETE ON wger_evidence_sources
 FOR EACH ROW EXECUTE FUNCTION protect_wger_evidence_history();
CREATE TRIGGER wger_evidence_keys_immutable BEFORE UPDATE OR DELETE ON wger_evidence_keys
 FOR EACH ROW EXECUTE FUNCTION protect_wger_evidence_history();
CREATE TRIGGER wger_evidence_imports_immutable BEFORE UPDATE OR DELETE ON wger_evidence_imports
 FOR EACH ROW EXECUTE FUNCTION protect_wger_evidence_history();
CREATE TRIGGER wger_evidence_rows_immutable BEFORE UPDATE OR DELETE ON wger_evidence_rows
 FOR EACH ROW EXECUTE FUNCTION protect_wger_evidence_history();
CREATE TRIGGER wger_strength_assessments_immutable BEFORE UPDATE OR DELETE ON wger_strength_assessments
 FOR EACH ROW EXECUTE FUNCTION protect_wger_evidence_history();
CREATE TRIGGER strength_evidence_quarantine_immutable BEFORE UPDATE OR DELETE ON strength_evidence_quarantine
 FOR EACH ROW EXECUTE FUNCTION protect_wger_evidence_history();

CREATE TRIGGER wger_strength_assessment_inputs_immutable BEFORE UPDATE OR DELETE ON wger_strength_assessment_inputs
 FOR EACH ROW EXECUTE FUNCTION protect_wger_evidence_history();
CREATE INDEX ix_wger_evidence_rows_source_date ON wger_evidence_rows(connection_id,date);
