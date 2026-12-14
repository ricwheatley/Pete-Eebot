-- No seeded permissions, grants to roles, cutover writer or data migration.
CREATE TABLE jefit_credentials (
    version uuid PRIMARY KEY,
    sequence bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
    connection_id uuid NOT NULL,
    provider text NOT NULL DEFAULT 'jefit' CHECK (provider='jefit'),
    profile_id bigint NOT NULL,
    account_id text NOT NULL,
    staged_by text NOT NULL CHECK (btrim(staged_by)<>''),
    staged_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (version,connection_id,profile_id),
    FOREIGN KEY (connection_id,provider,profile_id,account_id)
      REFERENCES provider_connections(id,provider,profile_id,account_id)
);
CREATE TABLE jefit_read_grants (
    id uuid PRIMARY KEY,
    version uuid NOT NULL UNIQUE,
    connection_id uuid NOT NULL,
    profile_id bigint NOT NULL,
    approved_by text NOT NULL CHECK (btrim(approved_by)<>''),
    approved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL CHECK (isfinite(expires_at) AND expires_at>approved_at),
    per_minute integer NOT NULL CHECK (per_minute>0),
    max_days integer NOT NULL CHECK (max_days BETWEEN 1 AND 366),
    fresh_seconds integer NOT NULL CHECK (fresh_seconds>0),
    UNIQUE (id,profile_id),
    FOREIGN KEY (version,connection_id,profile_id)
      REFERENCES jefit_credentials(version,connection_id,profile_id)
);
CREATE TABLE jefit_read_stops (
    grant_id uuid PRIMARY KEY REFERENCES jefit_read_grants(id),
    stopped_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE jefit_cutover_decisions (
    grant_id uuid PRIMARY KEY,
    profile_id bigint NOT NULL REFERENCES workout_source_fences(profile_id),
    approved_by text NOT NULL CHECK (btrim(approved_by)<>''),
    approved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (grant_id,profile_id) REFERENCES jefit_read_grants(id,profile_id)
);
CREATE TABLE jefit_save_reviews (
    target_id uuid PRIMARY KEY,
    profile_id bigint NOT NULL,
    connection_id uuid NOT NULL,
    account_id text NOT NULL,
    grant_id uuid NOT NULL REFERENCES jefit_cutover_decisions(grant_id),
    digest text NOT NULL CHECK (digest ~ '^[0-9a-f]{64}$'),
    saved_pairs jsonb NOT NULL CHECK (jsonb_typeof(saved_pairs)='array' AND jsonb_array_length(saved_pairs)>0),
    policy integer NOT NULL CHECK (policy=1),
    reviewer text NOT NULL CHECK (btrim(reviewer)<>''),
    reviewed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL CHECK (isfinite(expires_at) AND expires_at>reviewed_at),
    FOREIGN KEY (target_id,profile_id,connection_id,account_id)
       REFERENCES jefit_imports(target_id,profile_id,connection_id,account_id)
);
CREATE TABLE jefit_review_stops (
    target_id uuid PRIMARY KEY REFERENCES jefit_save_reviews(target_id),
    reviewer text NOT NULL CHECK (btrim(reviewer)<>''),
    stopped_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE FUNCTION stop_jefit_on_disconnect() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO jefit_read_stops(grant_id)
    SELECT id FROM jefit_read_grants WHERE connection_id=NEW.id
    ON CONFLICT DO NOTHING;
    RETURN NEW;
END;
$$;
CREATE TRIGGER stop_jefit_grant AFTER UPDATE OF connected ON provider_connections
    FOR EACH ROW WHEN (OLD.provider='jefit' AND OLD.connected AND NOT NEW.connected)
    EXECUTE FUNCTION stop_jefit_on_disconnect();

-- The inactive trial branch keeps its old conditions. Activated commands
-- have a different identity, one reservation and no automatic retries.
CREATE OR REPLACE FUNCTION check_jefit_trial() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM profile_command_targets t JOIN provider_connections c
        ON c.profile_id=t.profile_id AND t.connections->>'jefit'=c.id::text
        WHERE t.id=NEW.target_id AND c.id=NEW.connection_id AND c.provider='jefit'
        AND ((t.operation='jefit_trial_read' AND NOT c.connected)
          OR (t.operation='jefit_capture' AND c.connected AND NEW.ordinal=1 AND EXISTS (
            SELECT FROM jefit_read_grants g WHERE g.connection_id=c.id
              AND g.id::text=t.parameters->>'grant' AND g.expires_at>clock_timestamp()
              AND g.per_minute=(t.parameters->>'per_minute')::integer
              AND NOT EXISTS (SELECT FROM jefit_read_stops WHERE grant_id=g.id)
              AND NOT EXISTS (SELECT FROM workout_source_rollbacks WHERE profile_id=c.profile_id)
          )))
    ) THEN RAISE EXCEPTION 'Invalid JEFIT reservation'; END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION check_jefit_target() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT FROM profile_command_targets t WHERE t.id=NEW.target_id
        AND t.connections->>'jefit'=NEW.connection_id::text
        AND ((t.operation='jefit_evidence_offline'
          AND t.parameters=jsonb_build_object('start',NEW.start_date,'end',NEW.end_date))
        OR (t.operation='jefit_capture' AND EXISTS (
          SELECT FROM jefit_read_grants g WHERE g.connection_id=NEW.connection_id
            AND g.profile_id=NEW.profile_id AND g.id::text=t.parameters->>'grant'
            AND NEW.end_date-NEW.start_date < g.max_days
            AND t.parameters=jsonb_build_object('start',NEW.start_date,'end',NEW.end_date,
                'grant',g.id,'per_minute',g.per_minute)
            AND (NEW.coverage='unavailable' OR EXISTS (
                SELECT FROM jefit_trial_attempts a WHERE a.target_id=t.id
                AND a.connection_id=g.connection_id AND a.ordinal=1))
        )))) THEN RAISE EXCEPTION 'Unbound JEFIT observation'; END IF;
    RETURN NEW;
END;
$$;

CREATE FUNCTION check_jefit_review() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM jefit_imports i JOIN profile_command_targets t ON i.target_id=t.id
        JOIN jefit_read_grants g ON g.id=NEW.grant_id AND g.connection_id=i.connection_id
        WHERE i.target_id=NEW.target_id AND i.digest=NEW.digest AND t.operation='jefit_capture'
          AND t.parameters->>'grant'=NEW.grant_id::text AND i.coverage='partial'
          AND i.session_count=jsonb_array_length(NEW.saved_pairs)
          AND NEW.expires_at<=g.expires_at
          AND NEW.expires_at<=i.observed_at + g.fresh_seconds * interval '1 second'
    ) THEN RAISE EXCEPTION 'Unbound JEFIT review'; END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER jefit_review_bound BEFORE INSERT ON jefit_save_reviews
    FOR EACH ROW EXECUTE FUNCTION check_jefit_review();
CREATE TRIGGER retain_jefit_credentials BEFORE UPDATE OR DELETE ON jefit_credentials
    FOR EACH ROW EXECUTE FUNCTION retain_jefit_evidence();
CREATE TRIGGER retain_jefit_read_grants BEFORE UPDATE OR DELETE ON jefit_read_grants
    FOR EACH ROW EXECUTE FUNCTION retain_jefit_evidence();
CREATE TRIGGER retain_jefit_read_stops BEFORE UPDATE OR DELETE ON jefit_read_stops
    FOR EACH ROW EXECUTE FUNCTION retain_jefit_evidence();
CREATE TRIGGER retain_jefit_cutover_decisions BEFORE UPDATE OR DELETE ON jefit_cutover_decisions
    FOR EACH ROW EXECUTE FUNCTION retain_jefit_evidence();
CREATE TRIGGER retain_jefit_save_reviews BEFORE UPDATE OR DELETE ON jefit_save_reviews
    FOR EACH ROW EXECUTE FUNCTION retain_jefit_evidence();
CREATE TRIGGER retain_jefit_review_stops BEFORE UPDATE OR DELETE ON jefit_review_stops
    FOR EACH ROW EXECUTE FUNCTION retain_jefit_evidence();
