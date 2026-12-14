-- Restricted command metadata only. No grant, PAT, payload or workout evidence.
CREATE TABLE jefit_trial_attempts (
    target_id uuid NOT NULL REFERENCES profile_command_targets(id),
    ordinal smallint NOT NULL CHECK (ordinal BETWEEN 1 AND 3),
    connection_id uuid NOT NULL REFERENCES provider_connections(id),
    reserved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (target_id, ordinal)
);
CREATE INDEX jefit_trial_account ON jefit_trial_attempts(connection_id, reserved_at);

CREATE FUNCTION check_jefit_trial() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM profile_command_targets t JOIN provider_connections c
        ON c.profile_id=t.profile_id AND t.connections->>'jefit'=c.id::text
        WHERE t.id=NEW.target_id AND t.operation='jefit_trial_read'
        AND c.id=NEW.connection_id AND c.provider='jefit' AND NOT c.connected
    ) THEN
        RAISE EXCEPTION 'Invalid trial source';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER trial_source BEFORE INSERT ON jefit_trial_attempts
    FOR EACH ROW EXECUTE FUNCTION check_jefit_trial();

-- No matching result means transmission is uncertain. Block the entire account.
CREATE TABLE jefit_trial_results (
    target_id uuid NOT NULL,
    ordinal smallint NOT NULL,
    finished_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    blocked_until timestamptz NOT NULL,
    PRIMARY KEY (target_id, ordinal),
    FOREIGN KEY (target_id, ordinal) REFERENCES jefit_trial_attempts(target_id, ordinal)
);
CREATE TABLE jefit_trial_receipts (
    target_id uuid PRIMARY KEY REFERENCES profile_command_targets(id),
    outcome text NOT NULL CHECK (outcome IN
        ('agreed','denied','limit','throttled','access','unexpected','uncertain','expired','disagreed')),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER retain_trial_attempt BEFORE UPDATE OR DELETE ON jefit_trial_attempts
    FOR EACH ROW EXECUTE FUNCTION retain_profile_command_identity();
CREATE TRIGGER retain_trial_result BEFORE UPDATE OR DELETE ON jefit_trial_results
    FOR EACH ROW EXECUTE FUNCTION retain_profile_command_identity();
CREATE TRIGGER retain_trial_receipt BEFORE UPDATE OR DELETE ON jefit_trial_receipts
    FOR EACH ROW EXECUTE FUNCTION retain_profile_command_identity();
