CREATE FUNCTION valid_rest_groups(groups_map jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE STRICT AS $$
  SELECT jsonb_typeof(groups_map) = 'object' AND NOT EXISTS (
    SELECT FROM jsonb_each(groups_map)
    WHERE key NOT IN ('warmup','main','assistance','core','mobility','conditioning')
       OR jsonb_typeof(value) <> 'number' OR value::text !~ '^[0-9]{1,4}$'
       OR value > '1800'::jsonb
  )
$$;

CREATE FUNCTION valid_rest_overrides(overrides jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE STRICT AS $$
  SELECT jsonb_typeof(overrides) = 'object' AND NOT EXISTS (
    SELECT FROM jsonb_each(overrides)
    WHERE key <> key::uuid::text OR value = '{}'::jsonb OR NOT valid_rest_groups(value)
  )
$$;

CREATE TABLE profile_rest_policy (
    profile_id bigint NOT NULL REFERENCES user_profiles(id) ON DELETE RESTRICT,
    revision bigint NOT NULL CHECK (revision > 0),
    groups_map jsonb NOT NULL CHECK (valid_rest_groups(groups_map)),
    overrides jsonb NOT NULL CHECK (valid_rest_overrides(overrides)),
    actor text NOT NULL CHECK (btrim(actor) <> ''),
    recorded_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (profile_id, revision)
);
CREATE FUNCTION retain_rest_policy() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Rest revisions are immutable';
END $$;
CREATE TRIGGER rest_policy_immutable BEFORE UPDATE OR DELETE ON profile_rest_policy
    FOR EACH ROW EXECUTE FUNCTION retain_rest_policy();

ALTER TABLE training_plan_workouts ADD CONSTRAINT plan_rest_seconds CHECK (
    CASE WHEN details ? 'rest_policy' THEN (
        jsonb_typeof(details->'rest_policy'->'group') = 'string'
        AND valid_rest_groups(jsonb_build_object(coalesce(details->'rest_policy'->>'group',''),details->'rest_policy'->'seconds'))
    ) IS TRUE ELSE true END
);
