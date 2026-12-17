# Strength programme episode lifecycle

> Historical design record. [R3](training_retirement_handoffs/R3.md)
> preserves the former state at cutover. [R4A](training_retirement_handoffs/R4A.md)
> removes episode creation, transitions and training-max updates.
> Use JEFIT for all programme changes.

[Snapshot v1](plan_generation_context.md) supplies both loaded generators.
Assessment generation checks the episode owner and command calendar.
Blocks assemble again after assessment evaluation to pick up verified maxima.
Diagnostic metadata cannot link plans to episodes or authorize reassessment.

[Step 16 jobs](profile_command_contracts.md) resolve the persisted profile
before generation and use that exact profile for episode selection and
rollover. An existing owned active plan without the requested episode prevents
a new start. Null-owned plans remain separate. A plan created by an attempt
retains its command receipt. No episode prescription, assessment eligibility
or bootstrap rule changes.

[15's strength policy](scoped_strength_facts.md) supersedes the remaining
legacy-TM/global-difficulty descriptions: no persisted profile may borrow null
TMs, retained assessments require current input revisions, and new selections
use scoped reported-completion grants, or cap 2 when required evidence is unavailable. Existing
episode assignments and all historical assessment/quarantine records are retained.

Stage 3 introduced a canonical, profile-owned lifecycle for newly started
strength programmes. Stage 4 added profile ownership to assessment results and
training maxima, and Stage 5 added ownership to the compatibility plans generated for the
lifecycle. The immutable code-owned template is `pete-531-strength`, version
`1`:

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
ownership is stored once on `training_plans.profile_id`; weeks and workouts are
owned through their plan. A null plan owner is the legacy global compatibility
lane. Plan metadata contains a denormalized `strength_lifecycle` identity to support
diagnosis and recovery after plan persistence but before stage linkage; it is
not a second lifecycle authority.

## Plan ownership and selection

Managed assessment and Block 1/2/3 plans are saved with the episode's positive
persisted profile ID. A profile save deactivates only that profile's previous
active plan. Legacy generation writes a null owner and deactivates only the
previous null-profile plan. The database permits one active plan per non-null
profile plus one active legacy plan, all at the same time.

Lifecycle start, retry, linkage, and rollover use an exact profile-owned read;
they never fall back to legacy or another profile. A diagnostic metadata claim
is recoverable only when the plan's persisted owner also matches the episode.
Null-owned, wrong-profile, inactive, orphaned, ambiguous, or wrongly linked
plans fail explicitly rather than being adopted or reparented.

[Delivery 18](compatibility_retirement.md) requires exact persisted ownership
for presentation, start-date lookup, explicit trace and stored-week selection.
An absent plan stays absent. An inconsistent active episode is a conflict.
Settings-only presentation and trace are limited to the sole active null plan.
Missing and unauthorized trace IDs share `404 plan_not_found`. Neither SQL
preview overload is used by the runtime. Export requires an owned plan.

The Stage 5 migration backfills ownership only through the authoritative
episode -> stage -> generated plan link. Unlinked historical plans, including
metadata-only claims, remain null-owned. Profile deletion cascades through the
episode and plan aggregates; the stage-to-plan constraint is deferred `NO
ACTION`, which still prevents deleting a linked plan independently while
allowing both profile-owned branches to be deleted in one transaction.

## Assessment result ownership and transitional source evidence

Before every managed block generation, Pete evaluates the assessment plan
linked by `strength_episode_stages.generated_training_plan_id` for Stage 0 of
that same episode. It does not search for the globally latest test plan and it
does not infer ownership from diagnostic plan metadata. The evaluator verifies
the expected plan, stage, episode, profile, one-week shape, and test-week flag
before reading logs or writing evidence.

[Deliverable 14](wger_evidence_contracts.md) selects the persisted plan owner's
Wger source and requires durable scoped evidence for the full assessment window.
Source/plan/stage leases cover selection and atomic result/TM writes. Pre-14 owned
results/TMs are retained and quarantined without guessed source ownership.
15 supplies the scoped derived facts and null-TM eligibility policy below; its
personal unlock state uses [explicit completion reports](strength_completion_contracts.md).

Successful managed evaluation upserts both `strength_test_result` and
`training_max` with the episode's non-null `profile_id`. The existing
plan/week/lift test-result key and the profile/lift/date training-max key make
retries converge. A row already carrying different legacy/profile ownership is
an explicit conflict; it is not reparented.

Effective managed TMs are resolved independently per lift:

1. latest source-verified TM owned by the episode profile, only while its exact
   assessment input/coverage snapshot remains current;
2. the existing missing-value behavior otherwise. No older or null-owned fallback
   substitutes after the latest verified input becomes stale.

The immutable `PlanGenerationContext` records the selected source for each
lift. A complete scoped empty window writes no TMs and does not itself gate
calendar progression. Missing, failed, partial or unsupported scoped evidence
blocks managed assessment instead of reading global logs. Ineligible historical
owned TMs and null-owned fallback are excluded for every persisted profile.

Historical rows are deliberately not backfilled. Null-profile rows remain the
legacy global history. Local legacy callers retain latest null-plan test-week
selection plus null-profile test-result and TM writes.

## Stable semantic slots

The template defines twelve semantic roles such as
`bench.assistance.1`, `squat.assistance.2`, and `deadlift.core`. A role is not a
provider exercise ID. On episode creation Pete uses the existing assistance/core
candidate queries and the exact profile's eligible difficulty cap, samples each role
once, and persists the exercise in `strength_slot_assignments`. Blocks 1, 2,
and 3 consume those persisted assignments without rerandomizing or rechecking
current catalogue eligibility. A later catalogue change therefore does not
silently rewrite an episode.

Legacy generation without explicit assignments retains the previous weekly
random sampling behavior.

## Start and rollover

`pete lets-begin` now creates the episode, all four planned stages, the stable
slot assignments, and the Stage 0 compatibility plan under the existing plan
generation lock. Only an existing active plan for that exact owner can block a new start.
Null and other profiles’ plans stay separate.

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

Lifecycle identity and plan persistence are profile-owned and retry-aware. A stage already linked to a plan is not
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
owned by the strength lifecycle. [17b](unified_global_planner.md) applies the retained observation cutoff
and coordinates newly generated blocks. Assistance counts can change while
the assigned exercises and difficulties remain fixed. Existing plans survive. The old `training_cycle` and `training_blocks` tables are not
authoritative and are retained only for later cleanup.

Health and structured running use exact-owner rows. [Scoped strength](scoped_strength_facts.md)
supplies eligible workload and volume comparisons. Profile reports distinguish
unavailable evidence from zero. See [18](compatibility_retirement.md) for
retained objects and the unsupported owned repair path. Broader session and
outcome linkage and calendar progression policy remain separate.

The [15 completion contract](strength_completion_contracts.md) distinguishes an
operator's report that an exact prescribed exercise occurrence was completed from
calendar stage completion. Reporting/reassessment never advances, reopens or edits
an episode. Existing assignments are unaffected. New owned onboarding remains
limited: both loaded generators require all four current owned TMs, including the
assessment-week generator; no null-TM bootstrap or arbitrary owned values are added.
