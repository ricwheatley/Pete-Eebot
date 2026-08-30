# Plan Generation Context

`PlanGenerationContext` is the read-only application boundary for inputs used
when Pete-Eebot creates a normal four-week plan or a one-week strength-test
plan.

It exists so `PlanService` no longer discovers training maxes, running goals,
health history, and running history independently. Both generation routes now
request one immutable snapshot from `PlanGenerationContextAssembler`, then
adapt that snapshot to the existing `PlanFactory` signatures.

## Current flow

```text
current repositories, profile source, and legacy settings
                         |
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
- `running_goal`: the existing `RunningGoal` built from global settings;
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

## Source ownership in Stage 1

Stage 1 centralizes reads but intentionally does not migrate their ownership:

| Context input | Current source |
| --- | --- |
| Athlete reference | Persisted active default profile, with legacy profile settings fallback |
| Generation date | Required plan start-date argument supplied by the caller |
| Running goal | Global settings, including environment or code defaults |
| Training maxes | Existing persisted `training_max` read |
| Health observations | Existing `get_historical_metrics(180)` read |
| Running observations | Existing `get_recent_running_workouts(days=180, end_date=generation_date - 1 day)` read |

Empty, unavailable, and fallback sources are recorded explicitly. Provenance is
diagnostic only and does not influence coaching decisions or generated plans.

## Deliberate limits

`PlanGenerationContext` is a migration seam, not the final Athlete State or
`CoachingContextSnapshot` model. It does not introduce or change:

- readiness, recovery, progression, or load-coordination policy;
- capability, freshness, or confidence;
- programme templates, tracks, episodes, blocks, or assistance assignments;
- session/prescription aggregates;
- Wger export behavior;
- persistence schemas or configuration precedence.

It is also distinct from `ContextAssembler` in
`domain/unified_load_coordinator.py`. Stage 1 does not wire or change that
coordinator component.
