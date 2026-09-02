# Strength programme episode lifecycle

Stage 3 introduced a canonical, profile-owned lifecycle for newly started
strength programmes. Stage 4 adds profile ownership to the training-max and
strength-test evidence used by that lifecycle. The immutable code-owned template is
`pete-531-strength`, version `1`:

| Ordinal | Stage | Duration | Compatibility plan |
| --- | --- | ---: | --- |
| 0 | Strength assessment/test | 1 week | Existing strength-test generator |
| 1 | 5/3/1 Block 1 | 4 weeks | Existing unified 5/3/1 generator |
| 2 | 5/3/1 Block 2 | 4 weeks | Existing unified 5/3/1 generator |
| 3 | 5/3/1 Block 3 | 4 weeks | Existing unified 5/3/1 generator |

The lifecycle relationship is authoritative:

```text
strength_programme_episodes
    -> strength_episode_stages
        -> training_plans compatibility snapshot
            -> profile-owned strength_test_result
                -> profile-owned training_max
```

`training_plans`, `training_plan_weeks`, and `training_plan_workouts` remain the
current schedule, API, presentation, validation, and Wger-export model. Plan
metadata contains a denormalized `strength_lifecycle` identity to support
diagnosis and recovery after plan persistence but before stage linkage; it is
not a second lifecycle authority.

## Strength evidence ownership

Before every managed block generation, Pete evaluates the assessment plan
linked by `strength_episode_stages.generated_training_plan_id` for Stage 0 of
that same episode. It does not search for the globally latest test plan and it
does not infer ownership from diagnostic plan metadata. The evaluator verifies
the expected plan, stage, episode, profile, one-week shape, and test-week flag
before reading logs or writing evidence.

Successful managed evaluation upserts both `strength_test_result` and
`training_max` with the episode's non-null `profile_id`. The existing
plan/week/lift test-result key and the profile/lift/date training-max key make
retries converge. A row already carrying different legacy/profile ownership is
an explicit conflict; it is not reparented.

Effective managed TMs are resolved independently per lift:

1. latest TM owned by the episode profile;
2. latest legacy TM where `profile_id IS NULL` when that profile has no value
   for the lift;
3. the existing missing-value behavior when neither exists.

The immutable `PlanGenerationContext` records the selected source for each
lift. Missing AMRAP logs write nothing, leave existing effective values intact,
and do not gate calendar progression or block generation.

Historical rows are deliberately not backfilled. Null-profile rows remain the
legacy global history. Unmanaged callers retain globally latest test-week
selection plus null-profile test-result and TM writes.

## Stable semantic slots

The template defines twelve semantic roles such as
`bench.assistance.1`, `squat.assistance.2`, and `deadlift.core`. A role is not a
provider exercise ID. On episode creation Pete uses the existing assistance/core
candidate queries and the existing global difficulty cap, samples each role
once, and persists the exercise in `strength_slot_assignments`. Blocks 1, 2,
and 3 consume those persisted assignments without rerandomizing or rechecking
current catalogue eligibility. A later catalogue change therefore does not
silently rewrite an episode.

Legacy generation without explicit assignments retains the previous weekly
random sampling behavior.

## Start and rollover

`pete lets-begin` now creates the episode, all four planned stages, the stable
slot assignments, and the Stage 0 compatibility plan under the existing plan
generation lock. It refuses to replace or adopt an active legacy plan.

Sunday rollover follows:

```text
new episode
-> test week
-> Block 1
-> Block 2
-> Block 3
-> complete episode
-> next episode and new test week
```

There is no Block 4. The successor uses the same template key/version and makes
new assistance/core assignments. Legacy plans with no episode linkage continue
through the legacy indefinite four-week rollover path. Manual `pete plan`
generation is rejected while a managed episode is active.

Lifecycle generation is retry-aware. A stage already linked to a plan is not
generated twice, persisted slot assignments are reused, and a plan carrying the
expected lifecycle identity can be linked on retry after an interrupted write.
Ambiguous active-plan, stage, template, or assignment disagreement fails with an
operator-visible conflict.

## Current boundary and limitations

Stage transition remains calendar-only: the test stage rolls on its first
Sunday and each 5/3/1 stage rolls on its fourth Sunday. Missed work does not
pause or extend an episode. `CalendarStrengthStageTransitionPolicy` isolates
that transitional rule so a later freshness/evidence policy can replace it
without changing the persistence model.

Running remains concurrent content inside each compatibility plan and is not
owned by the strength lifecycle. Its goal inputs, planner, phases, and output
are unchanged. The old `training_cycle` and `training_blocks` tables are not
authoritative and are retained only for later cleanup.

Active-plan selection, health observations, running observations, Wger logs,
and exercise difficulty remain global. Stage 4 does not add a general
coaching-decision/effective-prescription model, capability freshness,
profile-scoped observations, a Session aggregate, or prescription/outcome
linkage.
