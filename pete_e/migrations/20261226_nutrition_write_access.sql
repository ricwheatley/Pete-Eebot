-- Existing and new pairings remain read-only until an owner explicitly opts in.
ALTER TABLE nutrition_reader ADD COLUMN writes_enabled_at timestamptz;
