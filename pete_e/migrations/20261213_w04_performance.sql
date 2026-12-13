-- Old rows retain their exact repetition shape. No catalog backfill.
ALTER TABLE training_plan_workouts
    ALTER COLUMN reps DROP NOT NULL,
    ADD CONSTRAINT plan_performance_dimension CHECK (
        CASE WHEN details ? 'performance' THEN (
            sets > 0 AND exercise_id IS NOT NULL AND NOT is_cardio
            AND jsonb_typeof(details->'performance')='object'
            AND (details->'performance'->>'exercise_uuid')::uuid IS NOT NULL
            AND CASE WHEN details->'performance'->>'performance_unit'='seconds' THEN
                reps IS NULL AND percent_1rm IS NULL
                AND jsonb_typeof(details->'duration_seconds')='number'
                AND (details->>'duration_seconds')::numeric > 0
                AND (details->>'duration_seconds')::numeric < 10000
                AND (details->'performance'->>'kind') IN ('duration_hold','weighted_hold','time_activity')
            ELSE reps > 0 AND NOT details ? 'duration_seconds'
                AND details->'performance'->>'performance_unit'='repetitions'
                AND details->'performance'->>'kind' IN ('weighted_repetitions','bodyweight_repetitions')
            END
            AND CASE details->'performance'->>'kind'
                WHEN 'bodyweight_repetitions' THEN coalesce(target_weight_kg,0)>=0
                WHEN 'weighted_hold' THEN target_weight_kg>0
                WHEN 'weighted_repetitions' THEN target_weight_kg>0
                ELSE coalesce(target_weight_kg,0)=0 END
        ) IS TRUE ELSE reps IS NOT NULL END
    );

ALTER TABLE wger_evidence_rows
    DROP CONSTRAINT wger_evidence_rows_check,
    DROP CONSTRAINT wger_evidence_rows_omission_reason_check,
    ADD CONSTRAINT wger_evidence_rows_omission_reason_check CHECK (omission_reason IN ('time_unsupported','distance_unsupported','repetitions_missing','repetitions_nonpositive','rule_mismatch')),
    ADD COLUMN duration_seconds numeric CHECK (duration_seconds > 0 AND duration_seconds < 'Infinity'::numeric),
    ADD COLUMN performance jsonb,
    ADD COLUMN prescribed_side text CHECK (prescribed_side IN ('left','right')),
    ADD COLUMN slot_entry_id bigint CHECK (slot_entry_id>0),
    ADD CONSTRAINT evidence_performance_dimension CHECK (
        (omission_reason IS NULL AND exercise_uuid IS NOT NULL
            AND set_number IS NOT NULL AND set_number > 0
            AND num_nonnulls(reps,duration_seconds)=1 AND coalesce(reps,1)>0)
        OR (omission_reason IS NOT NULL AND reps IS NULL AND duration_seconds IS NULL
            AND set_number IS NULL AND performance IS NULL)
    ),
    ADD CONSTRAINT evidence_performance_identity CHECK (
        CASE WHEN performance IS NULL THEN duration_seconds IS NULL AND prescribed_side IS NULL
        ELSE (
            (performance->>'exercise_uuid')::uuid=exercise_uuid
            AND (performance->>'performance_unit')=CASE WHEN reps IS NULL THEN 'seconds' ELSE 'repetitions' END
            AND (prescribed_side IS NULL OR (slot_entry_id IS NOT NULL AND performance->>'laterality'='unilateral'))
        ) IS TRUE END
    );
