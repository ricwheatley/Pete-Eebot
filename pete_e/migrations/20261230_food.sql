-- Immutable versions and receipts. Nutrition totals still come from nutrition_log.
SET LOCAL lock_timeout = '5s';
CREATE TABLE food_receipts (
    profile_id bigint NOT NULL REFERENCES user_profiles(id),
    event_id uuid NOT NULL,
    action text NOT NULL CHECK (action IN ('save','log','add','amend')),
    request_hash text NOT NULL,
    slot text,
    version integer CHECK (version > 0),
    log_id bigint REFERENCES nutrition_log(id),
    revision text,
    local_date date,
    meal jsonb NOT NULL CHECK (jsonb_typeof(meal) = 'object'),
    previous_entry jsonb,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (profile_id, event_id),
    CHECK ((action IN ('save','log')) = (slot IS NOT NULL)),
    CHECK ((slot IS NULL) = (version IS NULL)),
    CHECK ((action = 'save') = (log_id IS NULL)),
    CHECK ((action = 'save') = (revision IS NULL)),
    CHECK ((action = 'save') = (local_date IS NULL)),
    CHECK ((action = 'amend') = (previous_entry IS NOT NULL))
);
CREATE UNIQUE INDEX food_saved_version ON food_receipts (profile_id, slot, version)
    WHERE action = 'save';
CREATE UNIQUE INDEX food_daily_slot ON food_receipts (profile_id, local_date, slot)
    WHERE action = 'log';
CREATE UNIQUE INDEX food_entry_revision ON food_receipts (profile_id, log_id, revision)
    WHERE log_id IS NOT NULL;
