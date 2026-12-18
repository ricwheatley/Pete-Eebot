-- Keep event IDs, meal snapshots and the original slot date through delete/undo.
SET LOCAL lock_timeout = '5s';
ALTER TABLE nutrition_log
    ADD COLUMN deleted_at timestamptz,
    ADD COLUMN saved_slot text,
    ADD COLUMN saved_on date,
    ADD CONSTRAINT nutrition_saved_pair CHECK ((saved_slot IS NULL) = (saved_on IS NULL));

ALTER TABLE food_receipts
    DROP CONSTRAINT food_receipts_action_check,
    ADD COLUMN actor_id bigint,
    ADD COLUMN prior_revision text,
    ADD CONSTRAINT food_receipts_action_check
      CHECK (action IN ('save','log','add','amend','delete','restore')),
    ADD CONSTRAINT food_visibility_actor CHECK
      (action NOT IN ('delete','restore') OR (actor_id IS NOT NULL AND prior_revision IS NOT NULL));

UPDATE nutrition_log n SET saved_slot=r.slot, saved_on=r.local_date
FROM food_receipts r
WHERE r.action='log' AND r.profile_id=n.profile_id AND r.log_id=n.id;

-- Uniqueness applies to current consumption, not historical receipts.
CREATE UNIQUE INDEX food_active_slot ON nutrition_log (profile_id, saved_on, saved_slot)
    WHERE saved_slot IS NOT NULL AND deleted_at IS NULL;
DROP INDEX food_daily_slot;
ALTER INDEX food_active_slot RENAME TO food_daily_slot;
