-- No tokens or source switches are created by installation.
CREATE TABLE apple_push_feeds (
    profile_id bigint NOT NULL REFERENCES user_profiles(id),
    feed text NOT NULL CHECK (feed IN ('metrics','workouts')),
    token_hash text UNIQUE,
    issued_at timestamptz NOT NULL DEFAULT now(),
    attempted_at timestamptz,
    accepted_at timestamptz,
    latest_day date,
    records integer,
    skipped integer,
    error text,
    alerted_at timestamptz,
    PRIMARY KEY(profile_id,feed)
);
CREATE TABLE apple_push_receipts (
    profile_id bigint NOT NULL,
    feed text NOT NULL,
    digest text NOT NULL,
    received_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(profile_id,feed,digest),
    FOREIGN KEY(profile_id,feed) REFERENCES apple_push_feeds(profile_id,feed)
);
CREATE TABLE apple_push_mode (
    profile_id bigint PRIMARY KEY REFERENCES user_profiles(id),
    direct boolean NOT NULL DEFAULT false
);
