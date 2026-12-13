-- Retain historical jobs without inventing targets or delivery authority.
CREATE TABLE profile_command_targets (
    id UUID PRIMARY KEY,
    profile_id BIGINT NOT NULL REFERENCES user_profiles(id) ON DELETE RESTRICT,
    initial_plan_id BIGINT REFERENCES training_plans(id) ON DELETE RESTRICT,
    actor_key TEXT NOT NULL CHECK (btrim(actor_key) <> ''),
    actor JSONB NOT NULL CHECK (jsonb_typeof(actor) = 'object'),
    operation TEXT NOT NULL CHECK (btrim(operation) <> ''),
    parameters JSONB NOT NULL CHECK (jsonb_typeof(parameters) = 'object'),
    timezone_name TEXT NOT NULL CHECK (btrim(timezone_name) <> ''),
    local_date DATE NOT NULL,
    connections JSONB NOT NULL CHECK (jsonb_typeof(connections) = 'object'),
    recipients JSONB NOT NULL CHECK (jsonb_typeof(recipients) = 'array'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (id, profile_id)
);

CREATE FUNCTION retain_profile_command_identity() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Command and recipient identity is immutable and retained';
END;
$$;
CREATE TRIGGER retain_profile_command_targets BEFORE UPDATE OR DELETE ON profile_command_targets
    FOR EACH ROW EXECUTE FUNCTION retain_profile_command_identity();

CREATE TABLE profile_delivery_recipients (
    id UUID PRIMARY KEY,
    profile_id BIGINT NOT NULL REFERENCES user_profiles(id) ON DELETE RESTRICT,
    user_id BIGINT NOT NULL REFERENCES auth_users(id) ON DELETE RESTRICT,
    bot_id TEXT NOT NULL CHECK (bot_id ~ '^[0-9]+$'),
    telegram_user_id TEXT NOT NULL CHECK (telegram_user_id ~ '^[0-9]+$'),
    chat_id TEXT NOT NULL CHECK (chat_id ~ '^[0-9]+$' AND chat_id=telegram_user_id),
    active BOOLEAN NOT NULL DEFAULT true,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (id, profile_id)
);
CREATE UNIQUE INDEX active_profile_chat ON profile_delivery_recipients(profile_id,bot_id,chat_id) WHERE active;
CREATE FUNCTION retain_profile_recipient_identity() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' OR NOT OLD.active OR (to_jsonb(NEW) - 'active') IS DISTINCT FROM (to_jsonb(OLD) - 'active') THEN
        RAISE EXCEPTION 'Recipient identity is immutable and retained';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER retain_profile_delivery_recipients BEFORE UPDATE OR DELETE ON profile_delivery_recipients
    FOR EACH ROW EXECUTE FUNCTION retain_profile_recipient_identity();

CREATE FUNCTION check_profile_command_scope() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE item RECORD;
BEGIN
    IF NEW.initial_plan_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM training_plans WHERE id=NEW.initial_plan_id AND profile_id=NEW.profile_id
    ) THEN
        RAISE EXCEPTION 'Command plan must belong to the selected profile';
    END IF;
    IF NEW.actor_key IS DISTINCT FROM NEW.actor->>'actor_id' THEN
        RAISE EXCEPTION 'Command actor identity mismatch';
    END IF;
    FOR item IN SELECT key,value FROM jsonb_each_text(NEW.connections) LOOP
        IF NOT EXISTS (SELECT 1 FROM provider_connections WHERE id=item.value::uuid AND provider=item.key AND profile_id=NEW.profile_id) THEN
            RAISE EXCEPTION 'Command connection owner mismatch';
        END IF;
    END LOOP;
    FOR item IN SELECT value FROM jsonb_array_elements_text(NEW.recipients) LOOP
        IF NOT EXISTS (SELECT 1 FROM profile_delivery_recipients WHERE id=item.value::uuid AND profile_id=NEW.profile_id) THEN
            RAISE EXCEPTION 'Command recipient owner mismatch';
        END IF;
    END LOOP;
    RETURN NEW;
END;
$$;
CREATE TRIGGER check_profile_command_scope BEFORE INSERT ON profile_command_targets
    FOR EACH ROW EXECUTE FUNCTION check_profile_command_scope();

ALTER TABLE application_jobs ADD COLUMN command_target_id UUID REFERENCES profile_command_targets(id) ON DELETE RESTRICT;
CREATE INDEX application_jobs_command_target ON application_jobs(command_target_id, created_at);
CREATE FUNCTION retain_job_command_target() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.command_target_id IS DISTINCT FROM OLD.command_target_id THEN
        RAISE EXCEPTION 'Job command target is immutable';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER retain_job_target BEFORE UPDATE ON application_jobs
    FOR EACH ROW EXECUTE FUNCTION retain_job_command_target();
CREATE FUNCTION check_job_command_scope() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.command_target_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM profile_command_targets t WHERE t.id=NEW.command_target_id
          AND t.operation=NEW.operation
          AND (t.actor->>'user_id')::bigint IS NOT DISTINCT FROM NEW.requester_user_id
    ) THEN
        RAISE EXCEPTION 'Job requester/operation differs from retained target';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER check_job_command_scope BEFORE INSERT OR UPDATE OF command_target_id,operation,requester_user_id ON application_jobs
    FOR EACH ROW EXECUTE FUNCTION check_job_command_scope();

CREATE TABLE profile_command_deliveries (
    target_id UUID NOT NULL,
    profile_id BIGINT NOT NULL,
    recipient_id UUID NOT NULL,
    message_key TEXT NOT NULL,
    body TEXT NOT NULL CHECK (length(body) BETWEEN 1 AND 4000),
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'sent')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (target_id, recipient_id, message_key),
    FOREIGN KEY (target_id, profile_id) REFERENCES profile_command_targets(id, profile_id),
    FOREIGN KEY (recipient_id, profile_id) REFERENCES profile_delivery_recipients(id, profile_id)
);
CREATE TABLE profile_command_messages (
    target_id UUID NOT NULL REFERENCES profile_command_targets(id),
    message_key TEXT NOT NULL,
    body TEXT NOT NULL CHECK (length(body) > 0),
    PRIMARY KEY (target_id, message_key)
);
CREATE TRIGGER retain_profile_command_messages BEFORE UPDATE OR DELETE ON profile_command_messages
    FOR EACH ROW EXECUTE FUNCTION retain_profile_command_identity();
CREATE FUNCTION retain_command_delivery() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' OR OLD.status = 'sent'
       OR (to_jsonb(NEW) - 'status') IS DISTINCT FROM (to_jsonb(OLD) - 'status') THEN
        RAISE EXCEPTION 'Delivery body and outcomes are retained';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER retain_profile_command_deliveries BEFORE UPDATE OR DELETE ON profile_command_deliveries
    FOR EACH ROW EXECUTE FUNCTION retain_command_delivery();

ALTER TABLE training_plans ADD COLUMN command_target_id UUID UNIQUE;
ALTER TABLE training_plans ADD CONSTRAINT training_plan_command_owner
    FOREIGN KEY (command_target_id, profile_id) REFERENCES profile_command_targets(id, profile_id);
ALTER TABLE training_plans ADD CHECK (command_target_id IS NULL OR profile_id IS NOT NULL);
CREATE TRIGGER retain_plan_command_target BEFORE UPDATE ON training_plans
    FOR EACH ROW WHEN (OLD.command_target_id IS NOT NULL) EXECUTE FUNCTION retain_job_command_target();

CREATE FUNCTION check_command_delivery_recipient() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM profile_command_targets t WHERE t.id=NEW.target_id
        AND t.recipients ? NEW.recipient_id::text) THEN
        RAISE EXCEPTION 'Delivery recipient was not selected by the command';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER check_command_delivery_recipient BEFORE INSERT ON profile_command_deliveries
    FOR EACH ROW EXECUTE FUNCTION check_command_delivery_recipient();
