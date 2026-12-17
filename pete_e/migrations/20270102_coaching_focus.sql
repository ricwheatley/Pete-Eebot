-- An optional reminder for reports. Existing reply settings remain unchanged.
SET LOCAL lock_timeout = '5s';
ALTER TABLE talk_preferences
    ADD COLUMN focus text CHECK (focus IN ('running','strength','protein','sleep')),
    ALTER COLUMN detail DROP NOT NULL,
    ADD CONSTRAINT talk_preference_present CHECK (detail IS NOT NULL OR focus IS NOT NULL);
