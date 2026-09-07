-- Catalog rules are portable by UUID. No athlete, connection, prescription or
-- historical outcome is attributed by this migration. Intentionally independent
-- of wger_exercise's installation-scoped PK: retain rules across catalog removal.
CREATE TABLE exercise_performance_metadata (
    exercise_uuid UUID PRIMARY KEY,
    kind TEXT NOT NULL DEFAULT 'unknown',
    performance_unit TEXT NOT NULL DEFAULT 'unknown',
    load_unit TEXT NOT NULL DEFAULT 'unknown',
    laterality TEXT NOT NULL DEFAULT 'unknown',
    repetition_interpretation TEXT NOT NULL DEFAULT 'unknown',
    metadata_source TEXT NOT NULL DEFAULT 'unknown',
    CONSTRAINT exercise_performance_source CHECK (btrim(metadata_source) <> ''),
    CONSTRAINT exercise_performance_laterality CHECK (
        laterality IN ('unknown', 'bilateral', 'unilateral', 'alternating')
    ),
    CONSTRAINT exercise_performance_shape CHECK (
        (kind = 'unknown' AND performance_unit = 'unknown' AND load_unit = 'unknown'
            AND laterality = 'unknown' AND repetition_interpretation = 'unknown')
        OR
        (kind IN ('weighted_repetitions', 'bodyweight_repetitions')
            AND performance_unit = 'repetitions' AND load_unit = 'kg'
            AND (
                (laterality = 'unknown' AND repetition_interpretation = 'unknown')
                OR (laterality = 'bilateral' AND repetition_interpretation = 'total')
                OR (laterality IN ('unilateral', 'alternating')
                    AND repetition_interpretation IN ('total', 'per_side'))
            ))
        OR
        (kind IN ('duration_hold', 'weighted_hold', 'time_activity')
            AND performance_unit = 'seconds' AND repetition_interpretation = 'not_applicable'
            AND load_unit = CASE WHEN kind = 'weighted_hold' THEN 'kg' ELSE 'none' END)
    )
);

COMMENT ON TABLE exercise_performance_metadata IS
    'W02 catalog rules by exercise UUID, not ownership or historical performance evidence. Unknown is not zero activity.';

-- Existing integer-ID programming seeds have no verified performance UUID map.
-- Do not derive a kind, duration or side from names, roles or equipment.
INSERT INTO exercise_performance_metadata (exercise_uuid)
SELECT uuid FROM wger_exercise
ON CONFLICT (exercise_uuid) DO NOTHING;
