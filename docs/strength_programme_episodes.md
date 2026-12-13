# Strength programme episode lifecycle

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

Profile-facing presentation uses a whole-plan fallback: the authorized or
default profile's active plan first, otherwise the active legacy plan. It never
merges plans or selects another profile. If that profile has an active managed
episode, a missing or stage-disagreeing exact plan is a lifecycle conflict and
the legacy fallback is not used. Legacy no-profile methods and the one-argument
`sp_plan_for_day(DATE)` / `sp_plan_for_week(DATE)` functions read only null-owned
plans; two-argument overloads implement profile-over-legacy selection.

Explicit profile-facing plan-ID reads apply a separate persisted-owner check.
An ID is a locator rather than proof of authorization: active and historical
profile-owned rows require an exact `training_plans.profile_id` match, and
metadata cannot override that owner. A null-owned row is available only when it
is the sole active legacy plan and the resolved profile has neither an active
owned plan nor an active managed episode. Settings-only identity has access only
to that active legacy row. Missing and unauthorized IDs use one public
`404 plan_not_found` response. Trusted lifecycle, readiness, replacement, and
export paths keep their internally derived plan-ID reads.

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
legacy global history. Unmanaged callers retain globally latest test-week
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

Health and structured running now have profile-scoped readers, including
planning and readiness paths (Stages 9-11). Actual strength/adherence evidence,
exercise difficulty and remaining strength-derived consumers remain transitional.
13a/13b/14 now own Wger source identity, exports and raw evidence/assessment inputs;
new owned imports are not projected into the old global strength views.
Deliverable 12 withholds strength from profile workout reports and gates
unscoped browser/API commands; it does not change assessment algorithms. Profile-aware readers now
cover lifecycle, weekly calibration, metrics/plan APIs, browser plan
presentation, weekly messages, daily export context, active target repair, and
stored-week replacement. Stage 5 does not add a general coaching-decision
architecture, capability freshness, generalized profile-scoped observations, a
Session aggregate, or prescription/outcome linkage.

The [15 completion contract](strength_completion_contracts.md) distinguishes an
operator's report that an exact prescribed exercise occurrence was completed from
calendar stage completion. Reporting/reassessment never advances, reopens or edits
an episode. Existing assignments are unaffected. New owned onboarding remains
limited: both loaded generators require all four current owned TMs, including the
assessment-week generator; no null-TM bootstrap or arbitrary owned values are added.
