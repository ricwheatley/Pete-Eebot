-- Immutable command and registry rows supply actor, calendar and source zone.
ALTER TABLE provider_connections ADD CONSTRAINT jefit_source_identity
    UNIQUE (id, provider, profile_id, account_id);

CREATE TABLE jefit_imports (
    target_id uuid PRIMARY KEY,
    profile_id bigint NOT NULL,
    connection_id uuid NOT NULL,
    provider text NOT NULL DEFAULT 'jefit' CHECK (provider = 'jefit'),
    account_id text NOT NULL,
    start_date date NOT NULL,
    end_date date NOT NULL CHECK (end_date >= start_date),
    coverage text NOT NULL CHECK (coverage IN ('partial','empty','unavailable','stale','unsupported')),
    omissions text[] NOT NULL,
    observed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    revision bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
    session_count integer NOT NULL CHECK (session_count >= 0),
    digest text NOT NULL,
    CHECK (coverage NOT IN ('empty','unavailable') OR session_count = 0),
    UNIQUE (target_id, profile_id, connection_id, account_id),
    FOREIGN KEY (target_id, profile_id) REFERENCES profile_command_targets(id, profile_id),
    FOREIGN KEY (connection_id, provider, profile_id, account_id)
        REFERENCES provider_connections(id, provider, profile_id, account_id)
);

CREATE FUNCTION check_jefit_target() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT FROM profile_command_targets WHERE id = NEW.target_id
        AND connections->>'jefit' = NEW.connection_id::text
        AND operation = 'jefit_evidence_offline'
        AND parameters = jsonb_build_object('start', NEW.start_date, 'end', NEW.end_date)) THEN
        RAISE EXCEPTION 'Unbound JEFIT observation';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER jefit_target AFTER INSERT ON jefit_imports
    FOR EACH ROW EXECUTE FUNCTION check_jefit_target();

-- A session revision includes its entire ordered tree. Child views cannot
-- splice in another source, another revision or late-arriving sets.
CREATE TABLE jefit_sessions (
    target_id uuid NOT NULL,
    profile_id bigint NOT NULL,
    connection_id uuid NOT NULL,
    ordinal integer NOT NULL CHECK (ordinal >= 0),
    facts jsonb NOT NULL CHECK (jsonb_typeof(facts) = 'object'),
    account_id text GENERATED ALWAYS AS (facts->>'user_id') STORED NOT NULL,
    session_id bigint GENERATED ALWAYS AS ((facts->>'id')::bigint) STORED NOT NULL CHECK (session_id > 0),
    local_id bigint GENERATED ALWAYS AS ((facts->>'local_id')::bigint) STORED NOT NULL CHECK (local_id > 0),
    omissions text[] NOT NULL,
    PRIMARY KEY (target_id, ordinal),
    FOREIGN KEY (target_id, profile_id, connection_id, account_id)
        REFERENCES jefit_imports(target_id, profile_id, connection_id, account_id)
);

-- Seal each import at commit, including empty and unavailable observations.
CREATE FUNCTION check_jefit_count() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (SELECT count(*) FROM jefit_sessions WHERE target_id = NEW.target_id)
        <> NEW.session_count THEN
        RAISE EXCEPTION 'Incomplete JEFIT observation';
    END IF;
    RETURN NULL;
END;
$$;
CREATE CONSTRAINT TRIGGER jefit_count AFTER INSERT ON jefit_imports
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_jefit_count();

CREATE FUNCTION check_jefit_ordinal() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.ordinal >= (SELECT session_count FROM jefit_imports WHERE target_id = NEW.target_id) THEN
        RAISE EXCEPTION 'JEFIT observation outside retained import';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER jefit_ordinal BEFORE INSERT ON jefit_sessions
    FOR EACH ROW EXECUTE FUNCTION check_jefit_ordinal();

CREATE FUNCTION retain_jefit_evidence() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'JEFIT observations are retained';
END;
$$;
CREATE TRIGGER jefit_import_immutable BEFORE UPDATE OR DELETE ON jefit_imports
    FOR EACH ROW EXECUTE FUNCTION retain_jefit_evidence();
CREATE TRIGGER jefit_session_immutable BEFORE UPDATE OR DELETE ON jefit_sessions
    FOR EACH ROW EXECUTE FUNCTION retain_jefit_evidence();

CREATE VIEW jefit_logs AS
SELECT s.profile_id, s.connection_id, s.target_id, s.ordinal AS session_ordinal,
       s.session_id, s.local_id AS local_session_id, l.position AS log_position,
       l.item->>'local_id' AS log_id, l.item->>'exercise_id' AS exercise_ref,
       l.item AS facts
FROM jefit_sessions s
CROSS JOIN LATERAL jsonb_array_elements(NULLIF(s.facts->'logs', 'null'::jsonb)) WITH ORDINALITY l(item, position);

CREATE VIEW jefit_sets AS
SELECT l.profile_id, l.connection_id, l.target_id, l.session_ordinal,
       l.session_id, l.local_session_id, l.log_position, l.log_id, l.exercise_ref,
       x.position AS set_position, x.item->>'local_id' AS set_id, x.item AS facts
FROM jefit_logs l
CROSS JOIN LATERAL jsonb_array_elements(NULLIF(l.facts->'log_sets', 'null'::jsonb)) WITH ORDINALITY x(item, position);

-- Audit head only. No absence, edit clock or response conveys finality.
CREATE VIEW jefit_current_observations AS
SELECT DISTINCT ON (s.connection_id, s.session_id, s.local_id)
       s.profile_id, s.connection_id, s.session_id, s.local_id, s.target_id, s.ordinal
FROM jefit_sessions s JOIN jefit_imports i USING (target_id)
WHERE cardinality(s.omissions) = 0 AND cardinality(i.omissions) = 0 AND i.coverage = 'partial'
ORDER BY s.connection_id, s.session_id, s.local_id, i.revision DESC;
