-- Stage 7: nullable profile ownership for nutrition logs.
-- Existing rows remain null-owned because the historical schema contains no
-- authoritative source from which to derive an athlete profile.

ALTER TABLE nutrition_log
    ADD COLUMN profile_id BIGINT;

ALTER TABLE nutrition_log
    ADD CONSTRAINT fk_nutrition_log_profile
    FOREIGN KEY (profile_id)
    REFERENCES user_profiles(id) ON DELETE CASCADE;

-- Idempotency belongs to an ownership lane.  Global uniqueness would allow a
-- duplicate lookup for one profile to return another profile's row.
ALTER TABLE nutrition_log
    DROP CONSTRAINT ux_nutrition_log_dedupe_fingerprint;

DROP INDEX ux_nutrition_log_client_event_id;

CREATE UNIQUE INDEX ux_nutrition_log_profile_dedupe
    ON nutrition_log(profile_id, dedupe_fingerprint)
    WHERE profile_id IS NOT NULL;

CREATE UNIQUE INDEX ux_nutrition_log_legacy_dedupe
    ON nutrition_log(dedupe_fingerprint)
    WHERE profile_id IS NULL;

CREATE UNIQUE INDEX ux_nutrition_log_profile_client_event
    ON nutrition_log(profile_id, client_event_id)
    WHERE profile_id IS NOT NULL AND client_event_id IS NOT NULL;

CREATE UNIQUE INDEX ux_nutrition_log_legacy_client_event
    ON nutrition_log(client_event_id)
    WHERE profile_id IS NULL AND client_event_id IS NOT NULL;

CREATE INDEX ix_nutrition_log_profile_local_date
    ON nutrition_log(profile_id, local_date, eaten_at DESC, id DESC);

CREATE INDEX ix_nutrition_log_profile_id
    ON nutrition_log(profile_id, id);

COMMENT ON COLUMN nutrition_log.profile_id IS
    'Owning athlete profile; NULL identifies unattributed legacy nutrition history.';
