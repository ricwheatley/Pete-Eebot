# Plan Generation Context

`PlanGenerationContext` is the read-only application boundary for inputs used
when Pete-Eebot creates a normal four-week plan or a one-week strength-test
plan.

It exists so `PlanService` no longer discovers training maxes, running goals,
health history, and running history independently. Both generation routes now
request one immutable snapshot from `PlanGenerationContextAssembler`, then
adapt that snapshot to the existing `PlanFactory` signatures.

## Current flow (Stage 2)

```text
persisted default profile ----> profile-scoped running-goal repository
          |                                  |
          |                                  | missing row
          |                                  v
          |                         legacy running-goal settings
          |                                  |
          +-------------------------> RunningGoalResolver
                                             |
current training/observation reads ----------+
                                             v
                         LegacyPlanGenerationContextAssembler
                                             |
                                             v
                              PlanGenerationContext
                                             |
                                             v
                                     PlanService
                                             |
                                             v
                         existing PlanFactory and RunningPlanner interfaces
```

The production dependency container supplies the assembler to `PlanService`.
Direct `PlanService(dal)` construction uses the same legacy assembler for
backward compatibility.

## Current contract

The context contains:

- `athlete_ref`: the persisted default profile ID/slug when available, otherwise
  the legacy settings profile slug;
- `generation_date`: the requested plan start date;
- `running_goal`: the existing effective `RunningGoal`, read from the resolved
  profile's complete persisted row when present and otherwise built from global
  settings;
- `training_maxes`: the latest stored values returned by the existing DAL;
- `recent_health_observations`: the latest 180 `daily_summary` rows requested by
  the legacy generation flow;
- `recent_running_observations`: the existing 180-day running-workout query,
  ending on the day before `generation_date`;
- `provenance`: fixed, lightweight source and availability information for each
  input.

The context recursively freezes mappings and collections. `PlanService` asks it
for mutable copies only when adapting values to the unchanged legacy planner
interfaces.

## Source ownership after Stage 2

Stage 1 centralized reads. Stage 2 migrates only running-goal ownership:

| Context input | Current source |
| --- | --- |
| Athlete reference | Persisted active default profile, with legacy profile settings fallback |
| Generation date | Required plan start-date argument supplied by the caller |
| Running goal | Complete `profile_running_goals` row for the stable profile ID; complete global settings goal when the row is absent or the legacy path has no persisted profile/repository |
| Training maxes | Existing persisted `training_max` read |
| Health observations | Existing `get_historical_metrics(180)` read |
| Running observations | Existing `get_recent_running_workouts(days=180, end_date=generation_date - 1 day)` read |

Empty, unavailable, and fallback sources are recorded explicitly. Provenance is
diagnostic only and does not influence coaching decisions or generated plans.
`persisted_running_goal` identifies an authoritative persisted row even when
one or all of its goal fields are null. `legacy_settings` identifies the
compatibility fallback and its detail states whether the row, profile ID, or
repository was unavailable.

`RunningGoalResolver` owns this precedence once. Both context assembly and
`MetricsService.goal_state` use it, so plan generation, `/goal_state`, and the
coach-state reporting built from that endpoint cannot select different sources.
Profile authorization still happens before the reporting path asks for a goal.

Context assembly and resolution are read-only. They never insert, update,
bootstrap, merge, or repair a goal row. The schema migration also creates no
goal rows. See `docs/profile_running_goal_migration.md` for the deliberate
operator bootstrap situation.

## Deliberate limits

`PlanGenerationContext` and the current four-field `RunningGoal` remain
transitional representations, not the final Goal Portfolio, Athlete Model,
Athlete State, or `CoachingContextSnapshot`. Stage 2 does not introduce or
change:

- readiness, recovery, progression, or load-coordination policy;
- capability, freshness, or confidence;
- programme templates, tracks, episodes, blocks, or assistance assignments;
- session/prescription aggregates;
- Wger export behavior;
- persistence for other context inputs or unrelated configuration precedence.

It is also distinct from `ContextAssembler` in
`domain/unified_load_coordinator.py`. Stage 1 does not wire or change that
coordinator component.
