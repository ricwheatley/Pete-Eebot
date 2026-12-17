-- Each correction inserts a new label. Its event ID is also the save receipt.
SET LOCAL lock_timeout = '5s';
CREATE TABLE food_product_labels (
    profile_id bigint NOT NULL REFERENCES user_profiles(id),
    product_id uuid NOT NULL,
    revision integer NOT NULL CHECK (revision > 0),
    event_id uuid NOT NULL,
    request_hash text NOT NULL,
    gtin text CHECK (gtin ~ '^[0-9]{14}$'),
    label jsonb NOT NULL CHECK (jsonb_typeof(label) = 'object'),
    checked_by bigint NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (profile_id, product_id, revision),
    UNIQUE (profile_id, event_id)
);
CREATE INDEX food_product_barcode ON food_product_labels(profile_id, gtin)
    WHERE gtin IS NOT NULL;
