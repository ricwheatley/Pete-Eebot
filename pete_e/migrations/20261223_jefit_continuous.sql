-- A retained owner activation opts a daily grant into ongoing reads.
-- Legacy decisions, manual reads and shadow observations keep their limits.
CREATE TABLE jefit_continuous (
    grant_id uuid PRIMARY KEY REFERENCES jefit_daily_policies(grant_id)
        REFERENCES jefit_cutover_decisions(grant_id),
    enabled_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER retain_jefit_continuous BEFORE UPDATE OR DELETE ON jefit_continuous
    FOR EACH ROW EXECUTE FUNCTION retain_jefit_evidence();

-- New daily grants have no shadow access before owner activation.
ALTER TABLE jefit_read_limits
    ALTER COLUMN first_day DROP NOT NULL,
    ALTER COLUMN last_day DROP NOT NULL,
    ALTER COLUMN request_cap DROP NOT NULL,
    ADD CONSTRAINT complete_shadow_limits CHECK
        (num_nonnulls(first_day,last_day,request_cap) IN (0,3));

CREATE OR REPLACE FUNCTION check_jefit_limits() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT FROM profile_command_targets WHERE id=NEW.target_id
               AND operation='jefit_capture') AND NOT EXISTS (
        SELECT FROM profile_command_targets t
        JOIN jefit_read_grants g ON g.id::text=t.parameters->>'grant'
        JOIN jefit_read_limits l ON l.grant_id=g.id
        LEFT JOIN jefit_continuous live ON live.grant_id=g.id
        LEFT JOIN workout_source_fences f ON f.profile_id=g.profile_id
        WHERE t.id=NEW.target_id AND g.connection_id=NEW.connection_id
          AND (t.parameters->>'end')::date - (t.parameters->>'start')::date BETWEEN 0 AND g.max_days-1
          AND CASE WHEN live.grant_id IS NOT NULL THEN
              t.actor->>'machine_client_id'='jefit-daily'
              AND t.actor->>'auth_scheme'='system'
              AND t.actor->>'workout_phase' LIKE 'capture:%'
              AND (t.parameters->>'start')::date >= (f.boundary AT TIME ZONE f.source_zone)::date
              AND (t.parameters->>'end')::date < t.local_date
          ELSE
              (t.parameters->>'start')::date >= l.first_day
              AND (t.parameters->>'end')::date <= l.last_day
              AND (SELECT count(*) FROM jefit_trial_attempts a
                   JOIN profile_command_targets p ON p.id=a.target_id
                   WHERE a.connection_id=g.connection_id AND p.operation='jefit_capture'
                   AND p.parameters->>'grant'=g.id::text) < l.request_cap
          END
    ) THEN RAISE EXCEPTION 'Capture outside read authorization'; END IF;
    RETURN NEW;
END;
$$;
