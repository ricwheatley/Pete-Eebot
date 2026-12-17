-- Operational metadata only. A crash leaves the reservation charged until
-- the UTC budget window rolls over. Never retain prompts, responses or media.
SET LOCAL lock_timeout = '5s';
CREATE TABLE ai_usage (
    request_id uuid PRIMARY KEY,
    profile_id bigint NOT NULL REFERENCES user_profiles(id),
    started_at timestamptz NOT NULL,
    model text NOT NULL,
    use_case text NOT NULL,
    pricing_version text NOT NULL,
    outcome text NOT NULL CHECK (outcome IN
      ('pending','limited','success','invalid_response','refused','timeout',
       'rate_limited','rejected','unavailable','transport_error')),
    attempts smallint NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    latency_ms bigint CHECK (latency_ms >= 0),
    input_tokens bigint CHECK (input_tokens >= 0),
    cached_tokens bigint CHECK (cached_tokens BETWEEN 0 AND input_tokens),
    cache_write_tokens bigint CHECK (cache_write_tokens BETWEEN 0 AND input_tokens),
    output_tokens bigint CHECK (output_tokens >= 0),
    reasoning_tokens bigint CHECK (reasoning_tokens BETWEEN 0 AND output_tokens),
    estimated_nusd bigint CHECK (estimated_nusd >= 0),
    held_nusd bigint NOT NULL CHECK (held_nusd >= 0),
    CHECK (estimated_nusd IS NULL OR held_nusd = 0)
);
CREATE INDEX ai_usage_started ON ai_usage (started_at);
CREATE INDEX ai_usage_profile_started ON ai_usage (profile_id, started_at);
