# Profile equipment and achievable loads

## W04 generation inputs

Revision 41 retains the W03 inventory format and adds optional
`generation_seconds` (whole seconds 1–9999) and `generation_kg` (positive
calculated kg on a loaded setup). Use the same exact-profile CLI and revision
checks below. For a reviewed plank UUID use
`{"kind":"none","generation_seconds":30}` or choose 60. A reviewed row can
use `{"kind":"dumbbell","weights":[10,12],"generation_kg":11}` to select
10 kg per side. A weighted hold needs both inputs. Missing required values
reject generation. These fields never classify an exercise. Reviewed
body-weight and unweighted timed targets allow zero external kg without
a load configuration. See [performance contracts](exercise_performance_contracts.md).
The following W03 baseline still governs conventional loads.

W03 covers external kilograms on repetition prescriptions. An active persisted
profile owns a revisioned map from a shared catalog exercise UUID to **one
explicit setup**. Multiple bars can serve different lifts. Select the actual bar
and its usable plates for each lift. References to the same kit describe
availability for sequential use. This model does not allocate a room across
simultaneous athletes. No selection by name, integer alone, equipment labels,
default profile, other profile, historical performance or diagnostic data.
[Performance kinds](exercise_performance_contracts.md) remain unknown by default.

## Local operator procedure

Drain work for the affected profile and review unfinished
[exports](wger_export_contracts.md) before changing equipment. Use the
[schema runner](schema_management.md) to upgrade and verify revision 40.
No inventory is seeded. Before new loaded generation, confirm the actual UUIDs
in the installation's shared catalog and the usable equipment with the athlete.
Configure every weighted exercise including all four main lifts. A trusted
local operator with database access can use the profile management CLI.

```bash
pete equipment show --profile-id 41 > equipment.json
# Review the profile and edit the complete inventory in this private file.
pete equipment replace equipment.json
pete equipment show --profile-id 41
```

The initial document has expected revision 0 and an empty inventory. This
illustration uses synthetic identifiers. Substitute only verified UUIDs.

```json
{
  "profile_id": 41,
  "expected_revision": 0,
  "inventory": {
    "00000000-0000-4000-8000-000000000184": {
      "kind": "bar", "empty": 20, "symmetric": true,
      "plates": [{"kg": 1.25, "quantity": 4}, {"kg": 5, "quantity": 2}]
    },
    "00000000-0000-4000-8000-000000000002": {"kind": "dumbbell", "weights": [8, 10, 12]},
    "00000000-0000-4000-8000-000000000003": {"kind": "kettlebell", "weights": [8, 16, 24]},
    "00000000-0000-4000-8000-000000000004": {"kind": "adjustable_dumbbell", "minimum": 2, "maximum": 20, "increment": 0.5},
    "00000000-0000-4000-8000-000000000005": {"kind": "machine", "minimum": 5, "maximum": 100, "increment": 5},
    "00000000-0000-4000-8000-000000000006": {"kind": "none"}
  }
}
```

Replacement is atomic. Omission removes availability from the new revision.
A repeated identical request against its immediate successor returns that
revision. Stale edits fail. To undo an edit, review the old inventory and
submit it against the current revision. Keep the file private. The CLI uses a
trusted local actor and has no remote endpoint. SQL retains the actor,
timestamp and immutable profile/revision documents. The application validates
document contents and catalog membership. Do not write inventory via SQL.
The update locks the active profile exclusively. Plan writes and the Wger
source lease hold shared profile locks, so updates cannot race those decisions.
The command's retained owner still controls work and live authorization still applies.

## Calculation

[Equipment rules](../pete_e/domain/equipment.py) use hundredths of a kilogram
for equipment, matching the stored and wire scales. Positive finite equipment
values and total capacity are below 10,000 kg. Up to 2,048 UUIDs, 128 distinct
fixed values or denominations per setup and 1–128 physical plates per
denomination are supported. Reject duplicate keys, unknown fields, ambiguous
choices, invalid counts, noncanonical or missing catalog UUIDs and invalid ranges.

* Start with the empty bar. For each physical plate or equal-denomination
  pair, add its mass once to each previously reachable total. An odd spare
  cannot form a pair. Asymmetric loading requires explicit false.
* Fixed bells use the listed **per implement** weights. Adjustable dumbbells
  and stacks use minimum plus whole increments through a reachable maximum.
  No automatic doubling, side assumptions or volume changes.
* Choose nearest within range, breaking exact ties toward the lower load.
  Reject out-of-range targets instead of clamping. With the example bar,
  33 and 33.75 both yield 32.5 kg. 33.76 yields 35 kg.
* Missing assignments reject weighted work. A null target stays null with
  no weight configuration. A `none` setup rejects any supplied weight.
  Zero is not an external training target in this policy. Outcome zero and
  unknown remain distinct. No duration, side or body-weight inference.

## Persistence, display and replay

Both owned generators pass the unrounded percentage calculation to the atomic
[plan save](../pete_e/infrastructure/equipment_repository.py). Equipment is a
constraint at write time, outside the v1 evidence snapshot. Settings-only legacy
plans keep their old grid and cannot export. No historical row is rewritten.
A retained command receipt returns the saved plan without regeneration.

The effective target is `training_plan_workouts.target_weight_kg`. Exact day,
week and weekly message reads use that value. The console reports the maximum
per group at hundredth precision. The generation trace records `loads` for
each week and workout `details.load_history` carries the calculated value,
prescribed value, UUID, kind and inventory revision. Trace ordinals are one-based
within the generated week. Trace data is historical and cannot select a profile.
Leased calibration resolves the formula output, excludes missing prior targets
and skips unchanged loads. The writer rechecks evidence, owner, exercise,
previous target and equipment, appending changes to row history atomically.
Review changed prescriptions before any new completion assertion.

Normal export checks stored loads before readiness. Weekly readiness changes
sets and RIR. Daily export applies the requested multiplier to the effective
target and resolves it on the same equipment. The dry run and intent carry
`daily_load` when evaluated and `export_load` for the final value. A daily
override affects that export only. Plan previews continue showing stored loads.
Stored replacement never applies a daily change. For legacy owned rows the
stored value is the only known input. An unachievable row requires a new
valid prescription. Never repair it by guessing a previous calculation.

Fresh exports check the local UUID and inventory again before intent creation.
Building and verified retries check the frozen numbers and captured UUIDs
against the same owner's current equipment before writes. A missing setup,
changed implement kind or impossible weight blocks publication. Restore
compatible equipment or use the existing exact-ID staging recovery procedure.
No retry recalculates a frozen target. Published cleanup and completed replay
retain their existing journal checks. Changes cannot recall a published workout.
The single attested Wger slot, remote catalog verification and unknown-create
protections still apply. Confirm kilogram units on the installation before rollout.
The synthetic API contracts do not verify a deployed server's computed routine.

For rollback stop workers and reconcile pending effects. Preserve the database,
equipment history and provider journals. Restore the matching pre-upgrade backup
in isolation and reconcile subsequent changes before any cutover. Earlier code
cannot enforce these constraints. Keep exports disabled during recovery.
