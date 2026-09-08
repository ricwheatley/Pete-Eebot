# Plan Generation Context

`PlanGenerationContext` is the read-only application boundary for inputs used
when Pete-Eebot creates a normal four-week plan or a one-week strength-test
plan.

It exists so `PlanService` no longer discovers training maxes, running goals,
health history, and running history independently. Both generation routes now
request one immutable snapshot from `PlanGenerationContextAssembler`, then
adapt that snapshot to the existing `PlanFactory` signatures.

## Current flow (Stage 11)

```text
effective default or aggregate-owned profile
          |
          +----> profile-scoped running goal / training maxes
          |
          +----> ProfileHealthReader ----> authorized source health rows
          |
          +----> ProfileRunningReader ---> authorized Apple workout rows
                                             |
                                             v
                         LegacyPlanGenerationContextAssembler
                                             |
                                             v
                              PlanGenerationContext
                                             |
                                             v
                         existing PlanFactory / Wger export
```

The production dependency container supplies the assembler to `PlanService`.
Direct `PlanService(dal)` construction also composes the profile and running-goal
repositories when the DAL exposes a PostgreSQL pool. Test and genuinely legacy
adapters without that capability retain their existing compatibility behavior.

## Current contract

The context contains:

- `athlete_ref`: the persisted default profile ID/slug when available, otherwise
  the legacy settings profile slug;
- `generation_date`: the requested plan start date;
- `running_goal`: the existing effective `RunningGoal`, read from the resolved
  profile's complete persisted row when present and otherwise built from global
  settings;
- `training_maxes`: for managed strength episodes, the latest profile-owned
  value per lift with per-lift fallback to null-profile legacy history; for
  unmanaged generation, the latest null-profile legacy value per lift;
- `recent_health_observations`: up to 180 days of source-level Apple/Withings
  observations selected through the resolved profile's Stage 9 health scope;
- `recent_running_observations`: up to 180 days of profile-authorized structured
  Apple running workouts, ending on the day before `generation_date`;
- `provenance`: fixed, lightweight source and availability information for each
  input, including the effective training-max source selected for each lift.

The context recursively freezes mappings and collections. `PlanService` asks it
for mutable copies only when adapting values to the unchanged legacy planner
interfaces.

## Source ownership after Stage 11

Earlier stages centralized the reads and added running-goal, training-max, plan,
and health ownership. Stage 11 changes only structured provider running input:

| Context input | Current source |
| --- | --- |
| Athlete reference | Persisted active default profile, with legacy profile settings fallback |
| Generation date | Required plan start-date argument supplied by the caller |
| Running goal | Complete `profile_running_goals` row for the stable profile ID; complete global settings goal when the row is absent or the legacy path has no persisted profile/repository |
| Training maxes | Source-verified managed episode profile history over null-profile legacy fallback per lift; null-profile legacy history for unmanaged callers |
| Health observations | `ProfileHealthReader` over `get_health_history_for_profile`, ending the day before generation |
| Running observations | `ProfileRunningReader` over `get_recent_running_workouts_for_profile`, ending the day before generation |

Empty, unavailable, and fallback sources are recorded explicitly. Generation
persists a diagnostic `metadata.plan_generation_context` snapshot naming the
profile-scoped health and structured-running sources and the deliberately
global training sources;
metadata does not establish ownership or alter the generated prescription.
`persisted_running_goal` identifies an authoritative persisted row even when
one or all of its goal fields are null. `legacy_settings` identifies the
compatibility fallback and its detail states whether the row, profile ID, or
repository was unavailable.

`RunningGoalResolver` owns this precedence once. Both context assembly and
`MetricsService.goal_state` use it, so plan generation, `/goal_state`, and the
coach-state reporting built from that endpoint cannot select different sources.
Profile authorization still happens before the reporting path asks for a goal.

Profile-aware TM assembly is an explicit operation used only after a persisted
profile ID has been resolved. A settings-only athlete reference cannot be used
as profile ownership. `persisted_profile_training_max` and
`legacy_training_max_fallback` provenance values identify the effective source
per lift; mixed sources therefore remain visible without introducing a general
decision-record model.

Health and structured running use the same authoritative identity. Unmanaged
generation resolves the effective default once before loading health, running,
or running-goal input. Managed strength generation receives the episode owner
and looks up that exact profile, even if another profile is now default or the
owner has since been deactivated.
A null-owned legacy plan is not assigned to a persisted profile. The active
persisted default may combine its owned health with authorized null-owned
history; a non-default or inactive profile gets only its owned rows; and a
settings-only profile (`id=None`) gets only null-owned rows. Owned observations
retain source-level precedence and legacy values fill only missing owned
metrics.

Structured running follows the same access policy: the active persisted default
may read its owned workouts plus null-owned legacy workouts; a non-default or
inactive persisted profile reads only its owned workouts; and settings-only
operation (`id=None`) reads only null-owned workouts. The DAL rechecks current
default/active state on every read. Apple `workout_id` is the stable provider
natural identity and remains the primary key. An exact identity can therefore
occur only once; an import under a different owner cannot reassign or mutate it.
Different UUIDs on the same day remain separate observations and are never
collapsed by date, distance, or activity name.

Health is optional to the current plan algorithm. A scoped read failure records
`missing_unavailable` and preserves the established sparse-input result. It
never retries through `get_historical_metrics`, `get_historical_data`,
`get_daily_summary`, or `daily_summary`.

Running history is also optional. A scoped failure records
`missing_unavailable`, preserves the established sparse-history planner result,
and never retries through unrestricted `get_recent_running_workouts` or a mixed
daily aggregate.

Context assembly and resolution are read-only. They never insert, update,
bootstrap, merge, or repair a goal row. Stage 11 adds only nullable
`Workout.profile_id`; historical rows remain null-owned and no ownership is
backfilled. See `docs/profile_running_goal_migration.md` for the separate goal
bootstrap situation.

## Deliberate limits

`PlanGenerationContext` and the current four-field `RunningGoal` remain
transitional representations, not the final Goal Portfolio, Athlete Model,
Athlete State, or `CoachingContextSnapshot`. Stage 11 does not introduce or
change:

- readiness, recovery, progression, or load-coordination policy;
- capability, freshness, or confidence;
- the version-1 strength template, stage shape, or assistance assignments;
- session/prescription aggregates;
- Wger export behavior;
- persistence for other context inputs or unrelated configuration precedence.

Managed plans persist the context's profile ID and are selected exactly for
lifecycle, readiness, and calibration. Profile-facing readers prefer that
profile-owned plan and otherwise use the null-profile legacy plan as a whole.
The context is deliberately hybrid: health/recovery and structured Apple
running history are profile-scoped, while actual adherence, Wger/strength state,
exercise difficulty, and catalogue data remain global. It is not fully
profile-isolated. Capability freshness and a generalized
decision/effective-prescription architecture are not implemented.

It is also distinct from `ContextAssembler` in
`domain/unified_load_coordinator.py`. That optional component accepts separately
supplied, already-scoped health and running readers apart from its global
strength/adherence DAL. Failure of either scoped reader stays empty and never
calls an unrestricted DAL method. Production `PlanFactory` still uses its
established neutral fallback because it does not wire that component.

The unrestricted `get_recent_running_workouts` remains only behind the legacy
`GET /recent_workouts` reporting endpoint and operator-only
`scripts/run_ready.sql` diagnostic. Neither contributes to plan generation,
morning readiness, lifecycle generation, or coach-state running load. No global
workout refresh is required for scoped planning; legacy `daily_summary`
refreshes remain for unrelated compatibility consumers.

14's [evidence contract](wger_evidence_contracts.md) now supplies managed assessment
inputs from the plan owner's immutable Wger source. Unproven historical owned TMs
are retained/quarantined and excluded from effective owned values. The null-TM
fallback policy remains in 15. This does not wire the coordinator's broader
evidence assembler or change effective prescription propagation; both remain 17b.
