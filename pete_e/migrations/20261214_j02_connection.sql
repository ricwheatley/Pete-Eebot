-- Preserve the existing identity trigger, lifetime reservations and provider shapes.
ALTER TABLE provider_connections
    DROP CONSTRAINT provider_connections_provider_check,
    ADD CONSTRAINT provider_connections_provider_check
        CHECK (provider IN ('withings', 'dropbox', 'wger', 'jefit')),
    ADD CONSTRAINT jefit_explicit_account CHECK (
        provider <> 'jefit' OR (NOT legacy_default AND account_id ~ '^[1-9][0-9]*$')
    );
