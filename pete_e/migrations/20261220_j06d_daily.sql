-- Opt-in at grant issuance only. No existing grant is enrolled.
CREATE TABLE jefit_daily_policies (
    grant_id uuid PRIMARY KEY REFERENCES jefit_read_limits(grant_id),
    overlap_days integer NOT NULL CHECK (overlap_days BETWEEN 1 AND 366),
    saved_policy integer NOT NULL CHECK (saved_policy = 1)
);
CREATE TRIGGER retain_jefit_daily BEFORE UPDATE OR DELETE ON jefit_daily_policies
    FOR EACH ROW EXECUTE FUNCTION retain_jefit_evidence();
