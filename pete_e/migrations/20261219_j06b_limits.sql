-- Existing grants stay inert. No automatic assignment or cutover.
CREATE TABLE jefit_read_limits (
    grant_id uuid PRIMARY KEY REFERENCES jefit_read_grants(id),
    first_day date NOT NULL CHECK (isfinite(first_day)),
    last_day date NOT NULL CHECK (isfinite(last_day)),
    request_cap integer NOT NULL CHECK (request_cap > 0),
    CHECK (last_day - first_day BETWEEN 0 AND 365)
);
CREATE TRIGGER retain_jefit_limits BEFORE UPDATE OR DELETE ON jefit_read_limits
    FOR EACH ROW EXECUTE FUNCTION retain_jefit_evidence();

-- The ledger takes the account lock in a separate statement before INSERT.
-- Count every committed reservation including unsettled sends and throttles.
CREATE FUNCTION check_jefit_limits() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT FROM profile_command_targets WHERE id=NEW.target_id
               AND operation='jefit_capture') AND NOT EXISTS (
        SELECT FROM profile_command_targets t
        JOIN jefit_read_grants g ON g.id::text=t.parameters->>'grant'
        JOIN jefit_read_limits l ON l.grant_id=g.id
        WHERE t.id=NEW.target_id AND g.connection_id=NEW.connection_id
          AND (t.parameters->>'start')::date >= l.first_day
          AND (t.parameters->>'end')::date <= l.last_day
          AND (t.parameters->>'end')::date - (t.parameters->>'start')::date BETWEEN 0 AND g.max_days-1
          AND (SELECT count(*) FROM jefit_trial_attempts a
               JOIN profile_command_targets p ON p.id=a.target_id
               WHERE a.connection_id=g.connection_id AND p.operation='jefit_capture'
               AND p.parameters->>'grant'=g.id::text) < l.request_cap
    ) THEN RAISE EXCEPTION 'Capture outside read authorization'; END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER jefit_limits_bound BEFORE INSERT ON jefit_trial_attempts
    FOR EACH ROW EXECUTE FUNCTION check_jefit_limits();
