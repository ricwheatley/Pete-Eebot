-- Manual observations are independent of provider metrics and sync freshness.
SET LOCAL lock_timeout = '5s';
CREATE TABLE body_measurements (
    profile_id bigint NOT NULL REFERENCES user_profiles(id),
    local_date date NOT NULL,
    revision integer NOT NULL CHECK (revision > 0),
    event_id uuid NOT NULL,
    recorded_by bigint REFERENCES auth_users(id) ON DELETE SET NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    tape_cm jsonb NOT NULL CHECK (jsonb_typeof(tape_cm) = 'object'),
    skinfolds_mm jsonb NOT NULL CHECK (jsonb_typeof(skinfolds_mm) = 'object'),
    equation text,
    age_years smallint,
    body_fat_pct numeric(4,1),
    PRIMARY KEY (profile_id, local_date, revision),
    UNIQUE (profile_id, event_id),
    CHECK (tape_cm <> '{}' OR skinfolds_mm <> '{}'),
    CONSTRAINT body_measurements_jp3 CHECK (
        (skinfolds_mm = '{}' AND equation IS NULL AND age_years IS NULL AND body_fat_pct IS NULL)
        OR (equation IS NOT NULL AND age_years IS NOT NULL AND age_years BETWEEN 18 AND 120
            AND body_fat_pct IS NOT NULL AND body_fat_pct > 0 AND body_fat_pct < 100
            AND ((equation = 'men' AND skinfolds_mm ?& ARRAY['chest','abdomen','thigh'])
             OR (equation = 'women' AND skinfolds_mm ?& ARRAY['triceps','suprailiac','thigh'])))
    )
);
