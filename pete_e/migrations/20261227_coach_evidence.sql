-- No initial snapshot. The first successful routine refresh starts the timeline.
CREATE TABLE coach_prescriptions (
    revision bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    profile_id bigint NOT NULL,
    grant_id uuid NOT NULL,
    zone text NOT NULL,
    effective date NOT NULL,
    captured timestamptz NOT NULL,
    routine jsonb NOT NULL,
    FOREIGN KEY (grant_id,profile_id) REFERENCES jefit_read_grants(id,profile_id)
);
CREATE INDEX coach_prescription_history ON coach_prescriptions(profile_id,grant_id,zone,revision);
CREATE FUNCTION capture_coach_prescription() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO coach_prescriptions(profile_id,grant_id,zone,effective,captured,routine)
    SELECT g.profile_id,g.id,c.timezone_name,(NEW.synced_at AT TIME ZONE c.timezone_name)::date,
           NEW.synced_at,NEW.routine
    FROM jefit_read_grants g JOIN provider_connections c ON c.id=g.connection_id
    WHERE g.id=NEW.grant_id AND (SELECT routine - 'updated' FROM coach_prescriptions
        WHERE grant_id=g.id AND zone=c.timezone_name ORDER BY revision DESC LIMIT 1)
        IS DISTINCT FROM (NEW.routine - 'updated');
    RETURN NEW;
END $$;
CREATE TRIGGER capture_coach_prescription AFTER INSERT OR UPDATE ON jefit_routines
FOR EACH ROW EXECUTE FUNCTION capture_coach_prescription();

CREATE TABLE coach_approvals (
    sequence bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    request_id uuid UNIQUE NOT NULL,
    profile_id bigint NOT NULL REFERENCES user_profiles(id),
    zone text NOT NULL,
    actor text NOT NULL,
    recorded timestamptz NOT NULL,
    document jsonb NOT NULL CHECK(jsonb_typeof(document)='object')
);
CREATE INDEX coach_approval_history ON coach_approvals(profile_id,zone,sequence);
CREATE FUNCTION keep_coach_evidence() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Immutable coach evidence';
END $$;
CREATE TRIGGER keep_coach_prescriptions BEFORE UPDATE OR DELETE ON coach_prescriptions
FOR EACH ROW EXECUTE FUNCTION keep_coach_evidence();
CREATE TRIGGER keep_coach_approvals BEFORE UPDATE OR DELETE ON coach_approvals
FOR EACH ROW EXECUTE FUNCTION keep_coach_evidence();
