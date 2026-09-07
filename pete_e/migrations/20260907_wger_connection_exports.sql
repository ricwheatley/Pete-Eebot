-- No historical plan/export attribution. The old wger_export_log is retained.
ALTER TABLE provider_connections ADD CONSTRAINT provider_export_identity
    UNIQUE (id, provider, profile_id, installation_id, server_url, account_id);
ALTER TABLE training_plans ADD CONSTRAINT training_plan_export_owner UNIQUE (id, profile_id);

CREATE TABLE wger_export_installations (
    installation_id UUID PRIMARY KEY,
    server_url TEXT NOT NULL UNIQUE,
    UNIQUE (installation_id, server_url)
);
CREATE TABLE wger_export_sources (
    connection_id UUID PRIMARY KEY,
    provider TEXT NOT NULL DEFAULT 'wger' CHECK (provider = 'wger'),
    profile_id BIGINT NOT NULL,
    installation_id UUID NOT NULL,
    server_url TEXT NOT NULL,
    account_id TEXT NOT NULL,
    UNIQUE (connection_id, profile_id),
    UNIQUE (connection_id, installation_id),
    FOREIGN KEY (installation_id, server_url) REFERENCES wger_export_installations(installation_id, server_url),
    FOREIGN KEY (connection_id, provider, profile_id, installation_id, server_url, account_id)
      REFERENCES provider_connections(id, provider, profile_id, installation_id, server_url, account_id)
      ON DELETE RESTRICT
);
CREATE TABLE wger_export_intents (
    id UUID PRIMARY KEY,
    connection_id UUID NOT NULL,
    profile_id BIGINT NOT NULL,
    plan_id INTEGER NOT NULL,
    week_number INTEGER NOT NULL CHECK (week_number > 0),
    week_start DATE NOT NULL,
    request_key TEXT NOT NULL CHECK (btrim(request_key) <> ''),
    payload_hash TEXT NOT NULL,
    payload JSONB NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
    exercise_uuids JSONB NOT NULL CHECK (jsonb_typeof(exercise_uuids) = 'object'),
    phase TEXT NOT NULL DEFAULT 'building'
      CHECK (phase IN ('building', 'verified', 'published', 'complete', 'aborted')),
    previous_intent_id UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (connection_id, request_key),
    UNIQUE (id, connection_id),
    UNIQUE (id, connection_id, week_start),
    FOREIGN KEY (connection_id, profile_id) REFERENCES wger_export_sources(connection_id, profile_id),
    FOREIGN KEY (plan_id, profile_id) REFERENCES training_plans(id, profile_id) ON DELETE RESTRICT,
    FOREIGN KEY (previous_intent_id, connection_id, week_start)
      REFERENCES wger_export_intents(id, connection_id, week_start)
);
CREATE UNIQUE INDEX ux_wger_export_pending_week ON wger_export_intents(connection_id, week_start)
    WHERE phase NOT IN ('complete', 'aborted');

CREATE TABLE wger_export_operations (
    intent_id UUID NOT NULL REFERENCES wger_export_intents(id),
    operation_key TEXT NOT NULL,
    method TEXT NOT NULL CHECK (method IN ('POST', 'PATCH', 'DELETE')),
    path TEXT NOT NULL,
    request JSONB NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending' CHECK (state IN ('pending', 'done')),
    response JSONB,
    PRIMARY KEY (intent_id, operation_key),
    CHECK (state <> 'done' OR response IS NOT NULL)
);
CREATE TABLE wger_export_objects (
    connection_id UUID NOT NULL,
    installation_id UUID NOT NULL,
    resource_type TEXT NOT NULL CHECK (resource_type IN
      ('routine', 'day', 'slot', 'slot-entry', 'sets-config', 'weight-config',
       'repetitions-config', 'rir-config', 'rest-config', 'exercise', 'exercise-translation')),
    remote_id BIGINT NOT NULL CHECK (remote_id > 0),
    intent_id UUID NOT NULL,
    operation_key TEXT NOT NULL,
    deleted BOOLEAN NOT NULL DEFAULT false,
    PRIMARY KEY (installation_id, resource_type, remote_id),
    UNIQUE (connection_id, resource_type, remote_id),
    UNIQUE (connection_id, intent_id, resource_type, remote_id),
    UNIQUE (intent_id, operation_key),
    FOREIGN KEY (connection_id, installation_id) REFERENCES wger_export_sources(connection_id, installation_id),
    FOREIGN KEY (intent_id, connection_id) REFERENCES wger_export_intents(id, connection_id),
    FOREIGN KEY (intent_id, operation_key) REFERENCES wger_export_operations(intent_id, operation_key)
);
CREATE TABLE wger_export_weeks (
    connection_id UUID NOT NULL,
    week_start DATE NOT NULL,
    intent_id UUID NOT NULL,
    resource_type TEXT NOT NULL DEFAULT 'routine' CHECK (resource_type = 'routine'),
    routine_id BIGINT NOT NULL,
    PRIMARY KEY (connection_id, week_start),
    FOREIGN KEY (intent_id, connection_id, week_start)
      REFERENCES wger_export_intents(id, connection_id, week_start),
    FOREIGN KEY (connection_id, intent_id, resource_type, routine_id)
      REFERENCES wger_export_objects(connection_id, intent_id, resource_type, remote_id)
);
CREATE UNIQUE INDEX ux_wger_export_intent_routine ON wger_export_objects(intent_id)
    WHERE resource_type = 'routine';

CREATE FUNCTION protect_wger_export_identity() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE mutable TEXT[];
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Export provenance retention forbids deletion';
    END IF;
    mutable := CASE TG_TABLE_NAME
      WHEN 'wger_export_intents' THEN ARRAY['phase']
      WHEN 'wger_export_operations' THEN ARRAY['state', 'response']
      WHEN 'wger_export_objects' THEN ARRAY['deleted']
      ELSE ARRAY[]::TEXT[] END;
    IF (to_jsonb(OLD) - mutable) IS DISTINCT FROM (to_jsonb(NEW) - mutable) THEN
        RAISE EXCEPTION 'Export identity and intent are immutable';
    END IF;
    IF TG_TABLE_NAME = 'wger_export_operations' THEN
        IF OLD.state = 'done' AND to_jsonb(OLD) IS DISTINCT FROM to_jsonb(NEW) THEN
            RAISE EXCEPTION 'Acknowledged export operations are immutable';
        END IF;
    END IF;
    IF TG_TABLE_NAME = 'wger_export_objects' THEN
        IF OLD.deleted AND NOT NEW.deleted THEN
            RAISE EXCEPTION 'Retired export resource mappings cannot be revived';
        END IF;
    END IF;
    IF TG_TABLE_NAME = 'wger_export_intents' THEN
        IF OLD.phase <> NEW.phase AND NOT (
            (OLD.phase = 'building' AND NEW.phase IN ('verified', 'aborted')) OR
            (OLD.phase = 'verified' AND NEW.phase IN ('published', 'aborted')) OR
            (OLD.phase = 'published' AND NEW.phase = 'complete')
        ) THEN
            RAISE EXCEPTION 'Invalid export phase transition';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER wger_export_source_immutable BEFORE UPDATE OR DELETE ON wger_export_sources
  FOR EACH ROW EXECUTE FUNCTION protect_wger_export_identity();
CREATE TRIGGER wger_export_installation_immutable BEFORE UPDATE OR DELETE ON wger_export_installations
  FOR EACH ROW EXECUTE FUNCTION protect_wger_export_identity();
CREATE TRIGGER wger_export_intent_immutable BEFORE UPDATE OR DELETE ON wger_export_intents
  FOR EACH ROW EXECUTE FUNCTION protect_wger_export_identity();
CREATE TRIGGER wger_export_operation_immutable BEFORE UPDATE OR DELETE ON wger_export_operations
  FOR EACH ROW EXECUTE FUNCTION protect_wger_export_identity();
CREATE TRIGGER wger_export_object_immutable BEFORE UPDATE OR DELETE ON wger_export_objects
  FOR EACH ROW EXECUTE FUNCTION protect_wger_export_identity();
