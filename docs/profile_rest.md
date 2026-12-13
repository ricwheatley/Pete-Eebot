# Profile rest policies

W05 controls the rest interval in whole seconds for each prescribed occurrence.
It is independent of hold duration, run recovery intervals, actual rest and
[completion reports](strength_completion_contracts.md).

## Configure one active profile

After [schema upgrade](schema_management.md) to revision 42, a trusted local
operator with profile management access can review and replace the policy.
Confirm the intended profile ID and exercise UUIDs from the installation
catalog. Keep the file private. There is no new remote endpoint.

```bash
pete rest show --profile-id 41 > rest.json
# Review the complete document and edit groups and overrides.
pete rest replace rest.json
pete rest show --profile-id 41
```

Example with synthetic identifiers

```json
{
  "profile_id": 41,
  "expected_revision": 0,
  "groups": {
    "warmup": 45, "main": 180, "assistance": 90, "core": 50,
    "mobility": 0, "conditioning": 30
  },
  "overrides": {
    "00000000-0000-4000-8000-000000000615": {"main": 210}
  }
}
```

* Require whole JSON integers 0–1800 inclusive. Zero explicitly requests
  zero seconds. Reject booleans, strings, floats, nulls, duplicate keys,
  unknown groups, noncanonical or absent catalog UUIDs and empty override
  maps for individual exercises. Allow up to 2048 UUIDs.
* Start with revision 0 and two empty maps. Replace both maps together.
  Omission removes a setting. An identical immediate retry returns the saved
  revision. A conflicting or stale edit fails. Reapply a prior document
  against the latest revision to undo. The database retains actor, time
  and immutable revisions per owner. Use the CLI for validation.
* The writer locks the active profile exclusively. An owned plan save holds a
  shared profile lock while reading one policy for the entire plan. Retained
  commands must match the owner. No lookup by default, name or plan metadata.

## Resolution and replay

The [factory](../pete_e/domain/plan_factory.py) marks the actual template
slots. In weeks 1–3 the first three prescribed sets of each main lift are
warm-ups. Deload and assessment sets are working sets. Assistance and core
follow the chosen slots even when catalog pools overlap. For ordinary direct
saves without a slot, use the existing exercise ID role. Structured stretch
sessions use mobility and cardio uses conditioning. Notes have no interval.

The [resolver](../pete_e/domain/rest_policy.py) checks the exact UUID and
group together, then the owner's group, then these defaults.

| Group | Week 1 | Week 2 | Week 3 | Week 4 |
| --- | ---: | ---: | ---: | ---: |
| warmup | 60 | 60 | 60 | — |
| main | 150 | 165 | 180 | 90 |
| assistance | 75 | 90 | 105 | 60 |
| core | 45 | 60 | 75 | 45 |

Warm-ups get an independent one-minute default. The example changes a
specific lift's working rest to 210 while its warm-ups stay at 45.
Mobility and conditioning omit rest unless configured. Their settings
apply to the slot entry, leaving structured steps intact.

The [owned transaction](../pete_e/infrastructure/rest_repository.py) stores
each resolved interval in workout `details.rest_policy` with `seconds`,
`group`, `source`, policy `revision` and the UUID for an override.
The week trace records `payload.rest` with day, exercise and one-based
ordinal. This is prescription history outside snapshot v1. Diagnostics
never establish authority. Exact day/week reads retain the document.
Weekly text and morning targets show seconds. Console summaries separate
different groups or intervals. Readiness, calibration and daily adjustments
preserve the interval. Changed settings affect only newly generated plans.
A saved command returns the same plan. An uncommitted generation can use
the latest revision on its next attempt.

[Export and replacement](wger_export_contracts.md) project stored seconds
to each physical entry, including both sides. Exercise overrides require
the same catalog UUID. The v2 [2.5.0 schema](wger_openapi.yaml) and upstream
2.5 [RestConfig](https://github.com/wger-project/wger/blob/c1fca6bdf77d8ed80048d1b73a8da80cf36ee751/wger/manager/models/rest_config.py)
specify integer seconds 0–1800. [SlotEntry](https://github.com/wger-project/wger/blob/c1fca6bdf77d8ed80048d1b73a8da80cf36ee751/wger/manager/models/slot_entry.py)
selects rest configs by iteration. Send one `/api/v2/rest-config/` per
configured entry with iteration 1, operation r, step na and repeat false.
Expanded stretches carry the same interval to each step. A slot without
a provider entry can show a comment only. An incorrect or missing rest
readback blocks promotion. Retry the frozen intent under the existing
authorization, catalog, equipment, unit and journal gates. Raw synthetic
readback does not verify deployed timers, rounding or UI behavior.

Historical rows without a snapshot keep their pre-W05 export behavior,
including week-based main rest for legacy warm-ups. Never reconstruct
history from today's settings. Legacy previews have no stored rest to
display. Null-owned plans remain ineligible for export. Drain workers,
reconcile pending effects and back up before upgrade. For rollback restore
the matching backup in isolation and reconcile all later policy, journal,
evidence and receipt changes before cutover. Older code recalculates rest.
