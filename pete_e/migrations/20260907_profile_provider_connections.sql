-- Explicit operator binding only. No historical row or checkpoint adoption.
CREATE TABLE provider_connections (
    id UUID PRIMARY KEY,
    profile_id BIGINT NOT NULL REFERENCES user_profiles(id) ON DELETE RESTRICT,
    provider TEXT NOT NULL CHECK (provider IN ('withings', 'dropbox', 'wger')),
    account_id TEXT NOT NULL CHECK (btrim(account_id) <> ''),
    timezone_name TEXT NOT NULL CHECK (btrim(timezone_name) <> ''),
    server_url TEXT NOT NULL DEFAULT '',
    installation_id UUID,
    namespace_id TEXT NOT NULL DEFAULT '',
    health_folder_id TEXT NOT NULL DEFAULT '',
    workouts_folder_id TEXT NOT NULL DEFAULT '',
    source_start_at TEXT NOT NULL DEFAULT '',
    health_folder TEXT NOT NULL DEFAULT '',
    workouts_folder TEXT NOT NULL DEFAULT '',
    legacy_default BOOLEAN NOT NULL DEFAULT false,
    connected BOOLEAN NOT NULL DEFAULT false,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT provider_connection_shape CHECK (
        ((provider = 'wger' AND installation_id IS NOT NULL AND server_url <> '')
         OR (provider <> 'wger' AND installation_id IS NULL AND server_url = ''))
        AND ((provider = 'dropbox' AND namespace_id <> '' AND health_folder_id <> ''
              AND workouts_folder_id <> '' AND source_start_at <> ''
              AND health_folder LIKE '/_%' AND workouts_folder LIKE '/_%')
             OR (provider <> 'dropbox' AND namespace_id = ''
                 AND health_folder = '' AND workouts_folder = '' AND health_folder_id = ''
                 AND workouts_folder_id = '' AND source_start_at = ''))
    ),
    -- Lifetime reservation: disconnect does not release ownership or source keys.
    UNIQUE (profile_id, provider),
    UNIQUE (provider, server_url, account_id),
    UNIQUE (id, provider)
);
CREATE UNIQUE INDEX ux_provider_connection_legacy
    ON provider_connections(provider) WHERE legacy_default;
CREATE UNIQUE INDEX ux_dropbox_source_namespace
    ON provider_connections(namespace_id) WHERE provider = 'dropbox';
CREATE TABLE provider_source_checkpoints (
    connection_id UUID PRIMARY KEY,
    provider TEXT NOT NULL DEFAULT 'dropbox' CHECK (provider = 'dropbox'),
    last_file_processed_at TIMESTAMPTZ NOT NULL,
    FOREIGN KEY (connection_id, provider) REFERENCES provider_connections(id, provider) ON DELETE RESTRICT
);
CREATE FUNCTION protect_provider_connection_identity() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Provider identity retention forbids deletion';
    END IF;
    IF (to_jsonb(OLD) - 'connected') IS DISTINCT FROM (to_jsonb(NEW) - 'connected') THEN
        RAISE EXCEPTION 'Provider identity is immutable; rebinding is unsupported';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER provider_connection_identity_immutable
    BEFORE UPDATE OR DELETE ON provider_connections
    FOR EACH ROW EXECUTE FUNCTION protect_provider_connection_identity();
