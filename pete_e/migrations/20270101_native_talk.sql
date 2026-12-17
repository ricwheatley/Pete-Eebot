-- A private thread is identified by (profile, browser account, thread UUID).
-- Cleared turns keep only non-content replay fences. Never store image bytes.
SET LOCAL lock_timeout = '5s';
CREATE TABLE talk_turns (
    profile_id bigint NOT NULL REFERENCES user_profiles(id),
    user_id bigint NOT NULL REFERENCES auth_users(id) ON DELETE CASCADE,
    thread_id uuid NOT NULL,
    position integer NOT NULL CHECK (position > 0),
    event_id uuid NOT NULL,
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    request_hash text,
    question text CHECK (length(question) <= 2048),
    answer jsonb CHECK (jsonb_typeof(answer) = 'object'),
    cleared boolean NOT NULL DEFAULT false,
    PRIMARY KEY (profile_id, user_id, thread_id, position),
    UNIQUE (profile_id, user_id, event_id),
    CHECK ((cleared AND question IS NULL AND answer IS NULL AND request_hash IS NULL)
        OR (NOT cleared AND question IS NOT NULL AND request_hash IS NOT NULL))
);
CREATE INDEX talk_recent ON talk_turns(profile_id, user_id, started_at DESC) WHERE NOT cleared;
CREATE TABLE talk_preferences (
    profile_id bigint NOT NULL REFERENCES user_profiles(id),
    user_id bigint NOT NULL REFERENCES auth_users(id) ON DELETE CASCADE,
    detail text NOT NULL CHECK (detail IN ('brief', 'detailed')),
    PRIMARY KEY (profile_id, user_id)
);
