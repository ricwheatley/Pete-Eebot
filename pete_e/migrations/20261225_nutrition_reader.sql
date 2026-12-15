-- One optional, explicitly authorised read-only pairing per installation.
-- Never store the bearer. A new database starts with no nutrition reader.
CREATE TABLE nutrition_reader (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    pairing_id uuid NOT NULL UNIQUE,
    key_sha256 text NOT NULL CHECK (key_sha256 ~ '^[0-9a-f]{64}$'),
    profile_id bigint NOT NULL REFERENCES user_profiles(id) ON DELETE CASCADE,
    granted_by bigint NOT NULL REFERENCES auth_users(id) ON DELETE CASCADE,
    granted_at timestamptz NOT NULL DEFAULT now()
);
