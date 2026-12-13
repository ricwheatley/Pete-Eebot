-- Stage 3: profile-owned, versioned strength programme episodes.
-- Template policy remains code-owned; these tables persist only instantiated state.

CREATE TABLE strength_programme_episodes (
    id BIGSERIAL PRIMARY KEY,
    profile_id BIGINT NOT NULL
        REFERENCES user_profiles(id) ON DELETE CASCADE,
    template_key TEXT NOT NULL,
    template_version INTEGER NOT NULL,
    start_date DATE NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    predecessor_episode_id BIGINT
        REFERENCES strength_programme_episodes(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at TIMESTAMPTZ,
    CONSTRAINT ck_strength_programme_episode_template_key
        CHECK (btrim(template_key) <> ''),
    CONSTRAINT ck_strength_programme_episode_template_version
        CHECK (template_version > 0),
    CONSTRAINT ck_strength_programme_episode_status
        CHECK (status IN ('active', 'completed', 'cancelled')),
    CONSTRAINT ck_strength_programme_episode_completion
        CHECK (
            (status = 'completed' AND completed_at IS NOT NULL)
            OR (status <> 'completed')
        ),
    CONSTRAINT uq_strength_programme_episode_predecessor
        UNIQUE (predecessor_episode_id)
);

CREATE UNIQUE INDEX ux_strength_programme_episodes_one_active_profile
    ON strength_programme_episodes(profile_id)
    WHERE status = 'active';

CREATE TABLE strength_episode_stages (
    id BIGSERIAL PRIMARY KEY,
    episode_id BIGINT NOT NULL
        REFERENCES strength_programme_episodes(id) ON DELETE CASCADE,
    ordinal SMALLINT NOT NULL,
    stage_kind TEXT NOT NULL,
    block_number SMALLINT,
    planned_start_date DATE NOT NULL,
    duration_weeks SMALLINT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    generated_training_plan_id INTEGER
        REFERENCES training_plans(id) ON DELETE RESTRICT,
    transition_source TEXT,
    transition_reason TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    activated_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    CONSTRAINT uq_strength_episode_stage_ordinal UNIQUE (episode_id, ordinal),
    CONSTRAINT ck_strength_episode_stage_status
        CHECK (status IN ('pending', 'active', 'completed', 'cancelled')),
    CONSTRAINT ck_strength_episode_stage_template_shape CHECK (
        (
            ordinal = 0
            AND stage_kind = 'assessment'
            AND block_number IS NULL
            AND duration_weeks = 1
        )
        OR (
            ordinal BETWEEN 1 AND 3
            AND stage_kind = '531_block'
            AND block_number = ordinal
            AND duration_weeks = 4
        )
    )
);

CREATE UNIQUE INDEX ux_strength_episode_stages_generated_plan
    ON strength_episode_stages(generated_training_plan_id)
    WHERE generated_training_plan_id IS NOT NULL;

CREATE UNIQUE INDEX ux_strength_episode_stages_one_active
    ON strength_episode_stages(episode_id)
    WHERE status = 'active';

CREATE TABLE strength_slot_assignments (
    episode_id BIGINT NOT NULL
        REFERENCES strength_programme_episodes(id) ON DELETE CASCADE,
    slot_key TEXT NOT NULL,
    exercise_id INTEGER NOT NULL
        REFERENCES wger_exercise(id) ON DELETE RESTRICT,
    programmed_difficulty SMALLINT,
    difficulty_cap_used SMALLINT NOT NULL,
    selection_policy_version TEXT NOT NULL,
    candidate_pool_hash TEXT NOT NULL,
    eligible_candidate_count INTEGER NOT NULL,
    assigned_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (episode_id, slot_key),
    CONSTRAINT ck_strength_slot_assignment_key CHECK (btrim(slot_key) <> ''),
    CONSTRAINT ck_strength_slot_assignment_difficulty
        CHECK (programmed_difficulty IS NULL OR programmed_difficulty BETWEEN 1 AND 10),
    CONSTRAINT ck_strength_slot_assignment_cap
        CHECK (difficulty_cap_used BETWEEN 1 AND 10),
    CONSTRAINT ck_strength_slot_assignment_candidate_count
        CHECK (eligible_candidate_count > 0),
    CONSTRAINT ck_strength_slot_assignment_policy
        CHECK (btrim(selection_policy_version) <> ''),
    CONSTRAINT ck_strength_slot_assignment_hash
        CHECK (btrim(candidate_pool_hash) <> '')
);

COMMENT ON TABLE strength_programme_episodes IS
    'Profile-owned instances of a code-versioned strength programme template.';
COMMENT ON TABLE strength_episode_stages IS
    'Authoritative lifecycle stages; generated training plans are compatibility snapshots.';
COMMENT ON TABLE strength_slot_assignments IS
    'Canonical assistance/core exercise choices held stable for one strength episode.';

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pete_user') THEN
        GRANT ALL PRIVILEGES ON TABLE
            strength_programme_episodes,
            strength_episode_stages,
            strength_slot_assignments
        TO pete_user;
        GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public TO pete_user;
    END IF;
END $$;
