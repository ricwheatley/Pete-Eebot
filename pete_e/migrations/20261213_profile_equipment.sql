-- No inference from plans, performance rules or provider equipment.
CREATE TABLE profile_equipment (
    profile_id BIGINT NOT NULL REFERENCES user_profiles(id) ON DELETE RESTRICT,
    revision BIGINT NOT NULL CHECK (revision > 0),
    inventory JSONB NOT NULL CHECK (jsonb_typeof(inventory) = 'object'),
    actor TEXT NOT NULL CHECK (btrim(actor) <> ''),
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (profile_id, revision)
);
CREATE FUNCTION retain_profile_equipment() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Equipment revisions are immutable';
END $$;
CREATE TRIGGER profile_equipment_immutable BEFORE UPDATE OR DELETE ON profile_equipment
    FOR EACH ROW EXECUTE FUNCTION retain_profile_equipment();
