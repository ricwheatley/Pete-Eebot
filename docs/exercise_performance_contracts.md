# Exercise performance contracts

[W05 rest](profile_rest.md) applies independently of performance dimensions.
Both physical entries share the logical prescription’s interval.

## W04 implementation, 2026-12-13

[W02](#identity-storage-and-seeding) defines the UUID vocabulary below. This
section supersedes its historical limits on persistence, export and evidence.
No production UUID was classified automatically. Operators must review each
UUID against the selected installation before enabling a rule. See the
[W04 handoff](refactor_handoffs/W04.md) for proof and operational limits.

### Prescription and display

For owned generation, [performance targets](../pete_e/domain/performance_targets.py)
apply after the coordinator selects effective sets. A reviewed rule is stored
in workout `details.performance`, including the UUID and provenance. The same
row carries sets, external kg and either integer reps or
`details.duration_seconds` with SQL NULL reps. Timed prescriptions support
positive seconds below 10,000 with at most two decimal places. The
[save transaction](../pete_e/infrastructure/equipment_repository.py) rechecks
the rule, inventory revision when supplied, and achievable load. A changed
rule or generation revision fails the save. The final week trace records
`performance_targets` and the W03 load history remains separate. Effective
day/week reads, weekly text and the console use the stored target. The console
shows physical set and rep totals alongside the logical per-set instruction.

Only a reviewed UUID makes an ordinary strength template timed. Supply
[explicit generation inputs](profile_equipment.md) for weighted accessories
and seconds. The generic rep range never supplies seconds. Generated
body-weight reps start at zero external kg. An explicit added load uses the
same achievable-load gate as weighted work. Zero and null require no weight
config for body-weight and unweighted timed work. Weighted holds and weighted
reps require positive targets. A percentage row with a known rule requires
bilateral weighted repetitions. Managed progression and assessment accept
legacy repetitions or bilateral weighted reps only. Other targets stay fixed
during calibration. Weekly and daily adjustments still affect effective sets
and RIR, and daily load reductions resolve positive kg before side expansion.
Existing run and stretch prescriptions retain their separate paths.

Unknown rules keep conventional repetition handling and W03 equipment
checks. Missing sides remain unknown. Old rows without snapshots keep their
original shape even after catalog edits. Re-importing a window creates new
observations under current rules without modifying old revisions. Mismatches
with an old slot snapshot cannot establish a side. No rule grants ownership,
reporting authority or access to another Wger slot.

### API v2 and pinned Wger 2.5

Rechecked [schema 2.5.0](wger_openapi.yaml), the pinned
[slot computation](https://github.com/wger-project/wger/blob/c1fca6bdf77d8ed80048d1b73a8da80cf36ee751/wger/manager/models/slot_entry.py),
[serializers](https://github.com/wger-project/wger/blob/c1fca6bdf77d8ed80048d1b73a8da80cf36ee751/wger/manager/api/serializers.py),
[units](https://github.com/wger-project/wger/blob/c1fca6bdf77d8ed80048d1b73a8da80cf36ee751/wger/manager/consts.py),
[routine iteration](https://github.com/wger-project/wger/blob/c1fca6bdf77d8ed80048d1b73a8da80cf36ee751/wger/manager/models/routine.py)
and [logging](https://github.com/wger-project/wger/blob/c1fca6bdf77d8ed80048d1b73a8da80cf36ee751/wger/manager/models/log.py).
The amount field is shared. The entry's singular `repetition_unit`
distinguishes seconds from counts. Logs carry plural `repetitions_unit` and
nullable routine and slot-entry IDs. There is no native side field.

[Projection](../pete_e/application/wger_performance.py) resolves one TIME
unit with multiplier 1 or one ordinary REPETITIONS unit using the supported
English unit labels, and kg for positive external loads. Missing or ambiguous
units block publication. The intent freezes these IDs and explicit rounding
(0.01 seconds or kg, 1 repetition) to avoid account defaults. Iteration 1
replacement configs carry sets and the numeric amount. A 60-second hold
sends value 60 on the repetitions-config endpoint with a seconds entry.
The journal verifies these fields and rechecks unit bindings on replay.
No deployed rounding, schedule or client UI behavior has been established.

* Unilateral per-side reps and unilateral holds prescribe both sides. Each
  logical row yields two slots with separate entries, the same effective sets,
  amount and per-implement load, and distinct side labels. Only an exact
  acknowledged slot-entry ID on the source installation and connection can
  recover the **prescribed** side. Follow its journal parents into the
  published intent, check exercise and rule, and require a matching routine
  if supplied. An unmatched log retains unknown side. No label, ordinal in
  fetched logs or reconstructed set number establishes performance or completion.
* Bilateral and total-count work use one entry. A unilateral total does not
  allocate counts. Alternating totals count single actions, including odd
  totals. Alternating per-side counts use one alternating sequence with one
  left/right pair per count. No starting side is assumed. The external-volume
  proxy uses the recorded count once for this sequence.
* Example for a dumbbell row at 10 kg, three sets of eight per side.
  The plan contributes 3 × 8 × 10 × 2 = 480 kg to the external-load proxy.
  Six actual eight-rep logs contribute 6 × 8 × 10 = 480 kg. Three logs only
  contribute 240 kg. No missing set or side is synthesized.

### Outcome eligibility

The bound importer multiplies positive TIME amounts by the catalog's positive
integer seconds multiplier only for reviewed timed rules. It preserves
observed kg including unknown or zero. Distance, missing time conversion,
unknown timed rules, incompatible dimensions or unexpected positive kg on
unweighted time stay omissions. Missing and nonpositive amounts remain gaps.
Invalid units or malformed accepted values fail the window. Source UUID
checks, raw retention, moved IDs and exact command retry receipts still apply.

Leased facts expose reviewed `performance_outcomes` and the sum of observed
seconds, null if absent. Seven-day freshness applies. Repetition coverage is
unsupported for time alone and partial for mixed reps and time. No timed
work feeds kg × reps, nondeclining counts, TMs or empty-window decisions.
A body-weight target without added load cannot provide an adherence denominator.
Observed zero external kg never quantifies body mass or effort. Completion
reports still reference one exact owned logical workout including its rule.

---

## Historical W02 baseline

15 now supplies [explicit reported completion and scoped difficulty](strength_completion_contracts.md).
Operator reports establish exact owned prescription completion; Wger observations
remain separate performance evidence. No provider/export mapping supplies completion
authority, no historical row is attributed, and all existing rollout gates remain.

W02 adds shared catalog rules and canonical target validation. It does not adopt
new performance semantics in persisted plans, provider output or derived facts.
The [working plan](refactor_delivery_plan.md) owns sequencing; [W01's wire and
identity evidence](wger_payload_outcome_contracts.md) and [12's authority
gates](profile_authority_contracts.md) remain applicable.

14 supersedes the transient/global persistence limitations below. See
[source-owned evidence contracts](wger_evidence_contracts.md) for retained raw
responses, omissions/session references, durable coverage, numeric resource keys,
source UUID checks, managed assessment/calibration and historical quarantine.
The following W02 descriptions preserve its original bounded behavior. New owned
observations do not feed the old global derived views; 15 owns those consumers.
No known-kind production rules, duration/side adoption or provider output changed.

[Profile equipment](profile_equipment.md) now constrains external load by
UUID and exact owner. It does not assert a performance kind or laterality.

## Identity, storage and seeding

`domain/exercise_performance.py::ExercisePerformance` is an immutable catalog
entity keyed by the upstream **exercise UUID**. Numeric exercise/translation IDs
and display names are not performance keys. `exercise_performance_metadata`
stores its rule fields, with a UUID primary key and database checks matching the
domain vocabulary and permitted combinations. `metadata_source` describes rule
provenance; it is never account, profile or evidence ownership.

The table intentionally has no foreign key to `wger_exercise`: catalog rules can
be curated before local catalog import and survive catalog removal. The DAL
resolves current numeric IDs with a left join on `wger_exercise.uuid`. Missing
catalog IDs are absent from the returned dictionary; a known catalog UUID with
no metadata returns an explicit unknown rule. Database failures propagate, rather
than becoming unknown/empty results. Stored invalid rules fail construction.

The forward migration `20260906_w02_exercise_performance` inserts unknown rules
for existing UUIDs. `CatalogSyncService` calls
`PostgresDal.seed_exercise_performance_metadata()` after catalog upsert; repeated
seeding uses `ON CONFLICT DO NOTHING` and preserves reviewed rules. The trusted
`save_exercise_performance_metadata()` DAL method accepts explicit validated
rules and updates by UUID. There is no public editing endpoint or automatic
curation job. Existing programming difficulty/eligibility overrides are separate.

**No known-kind production seeds are introduced.** Existing main/assistance/core
seeds contain integer IDs, names and role/difficulty values, but no reviewed
UUID-to-performance map. Inferring rules from those names, equipment or roles
would violate this contract. Synthetic UUIDs in tests are not production seeds.
An operator-reviewed UUID rule set is a later prerequisite for actual adoption.
Catalog refresh filtering still prefers English/standard equipment and retains
protected integer IDs; W02 does not certify that filter across installations.

Current lookup remains single-installation. A UUID match makes a catalog rule
portable; it does not authorize a server switch or make numeric plan/log IDs
portable. 13a now provides the [durable server/account binding](provider_connection_contracts.md)
and restricts execution to the immutable legacy Wger slot. Numeric catalog tables
remain single-installation. [13b](wger_export_contracts.md) freezes export exercise
UUIDs and verifies numeric references on the selected installation; it does not
remap catalog IDs or activate another account. 14 must isolate evidence before
additional-account execution. UUID rules confer no account authority.

## Canonical performance and interpretation

| Kind | Performance unit | Load unit and target validation |
| --- | --- | --- |
| `unknown` | `unknown` | `unknown`; no asserted side/rep interpretation |
| `weighted_repetitions` | `repetitions` | `kg`; finite positive external load |
| `bodyweight_repetitions` | `repetitions` | `kg` for optional added external load; null, zero or finite positive permitted |
| `duration_hold` | `seconds` | `none`; null or zero external load |
| `weighted_hold` | `seconds` | `kg`; finite positive external load |
| `time_activity` | `seconds` | `none`; null or zero external load |

`PerformancePrescription` holds the same exercise UUID, positive integral sets,
and either positive integral repetitions or finite positive `duration_seconds`.
`validate_performance_prescription()` rejects mismatched UUIDs, conflicting
dimensions, booleans, fractional counts, negative/nonfinite loads and invalid
duration. Seconds can be fractional; a 30/60-second hold has no repetitions.
It does not convert minutes, round loads, estimate body mass or invent targets.
Kg is external load, not body mass, total system mass or load per implement.
Equipment/per-implement resolution belongs to W03/W04. Added-load bodyweight
repetitions are permitted; assisted/negative-load semantics are unsupported.

| Laterality | Repetition interpretation | Meaning per prescribed set |
| --- | --- | --- |
| `bilateral` | `total` | One repetition is one movement performed with both sides together; do not multiply by two. |
| `unilateral` | `per_side` | Entered count applies to one side's set. W04 must explicitly map the intended sides and separately log left/right. |
| `unilateral` | `total` | Entered count is shared across the intended sides. Distribution and side identity are not specified by the count. |
| `alternating` | `total` | Each single-side action counts once across the sequence. An odd total is valid and does not identify the starting/extra side. |
| `alternating` | `per_side` | Entered count is the target for each intended side in the alternating sequence. No automatic doubling is performed. |
| `unknown` | `unknown` | Repetition dimension may be known while side interpretation remains unavailable. |

Timed kinds use `not_applicable` repetition interpretation and may have any
declared laterality. Unilateral hold duration describes one side's hold;
metadata alone does not say which sides were prescribed or performed. No
automatic set, repetition, duration or volume multiplication/division occurs.
Alternating time activity does not imply a repetition count. Left/right are
outcome/intent attributes, not laterality values. Mixed rep-plus-hold routines,
distance, speed, cadence and side-specific resource variants require later
contracts; they cannot be squeezed into these canonical values.

## Compatibility boundary and actual callers

The existing `entities.py::Exercise` remains a legacy repetition prescription
with installation-scoped integer ID. W02 introduces a separate catalog entity
and target value so that merely reading current catalog metadata cannot rewrite
old plans or manufacture historical duration/side facts. There is no automatic
hydration into generation, plan persistence or export. The new validator is a
domain API for explicit canonical targets, not a claim that Wger can send them.

Unknown canonical metadata fails by default. An explicit
`allow_legacy_repetitions=True` validates the repetition shape and returns
`legacy_repetitions`, rather than `explicit`. That compatibility result does not
establish kind, units, laterality or evidence coverage. Known kind with unknown
sides validates dimensions only; `explicit` is not a provider capability result.

`validate_plan_prescriptions()` and `validate_wger_payload_prescriptions()` keep
their original compatibility behavior: positive integral sets/reps for ordinary
strength rows; finite positive percentage and target weight for percentage rows;
no universal positive-external-load requirement on other repetition rows. Cardio
and stretch exceptions stay unchanged. They do not consume new canonical targets.
A valid canonical duration target cannot yet be persisted or exported through
these legacy paths; it is **unsupported until W04**, not a repetition target.
Existing comments such as timed/per-side hints do not implement semantics.

| Inspected consumer boundary | W02 result / remaining responsibility |
| --- | --- |
| `catalog_sync.py`, `application/wger_sync.py`, CLI/catalog script | Canonical sync seeds unknown UUID rules. No provider write. Names remain presentation/filter input, never a rule key. |
| DAL catalog upserts, programming pools, `schedule_rules.py` | Reviewed performance rules are separate from integer-ID role/difficulty seeds. Existing selection, core rep envelope, mobility descriptions and rest policy stay compatible. |
| `entities.py`, both domain/infrastructure `plan_mapper.py`, `plan_factory.py`, `progression.py` | Legacy rep-shaped entities and mapper conversions remain. W04 must carry explicit targets and catalog identity; [17b](unified_global_planner.md) projects effective sets and run instructions within the existing representation. |
| `mappers/wger_mapper.py`, `services.py::WgerExportService`, sender/replacement/client | Same legacy payload, annotation, validation and config writes, including implicit units/rounding and no side expansion. W01 golden requests remain unchanged. W03/W04/W05 retain load, mapping and rest policies; 13b retains remote ownership. |
| `plan_persistence.py`, DAL plan/readiness rows and migration constraints | No target/duration/side columns or prescription snapshots added. Do not pass canonical targets as extra legacy dictionary fields expecting retention. |
| `wger_workout_ingestor.py`, `domain/wger_workouts.py` | Accepted `WgerWorkoutSet` shape/order/normalization unchanged; omitted rows now have transient reasons and window coverage (below). |
| `application/wger_workout_sync.py`, daily sync, orchestrator, CLI, jobs | Sync preserves the enriched summary across refresh results. CLI summary text/status counts stay compatible; daily/global workflows do not yet persist or propagate omission provenance. |
| DAL reconcile/log reads, `strength_test.py`, `progression_service.py`, `lift_log.py` | No change to global deletes, accepted-row schema or assessment evidence. 14 must persist/scopingly select omitted/raw evidence and audit ambiguous old derived results. |
| Actual-volume/materialized views, difficulty, validation/adherence, `profile_health.py`, context/readiness/report consumers | Existing trusted calculations do not consume W02 metadata/coverage. 15 must prevent missing, null-load and unsupported evidence becoming zero-volume/non-adherence decisions. Public strength remains explicitly unavailable under 12. |

## Omitted outcomes are evidence gaps

The importer still accepts only repetitions and still makes the same provider
reads and repository writes. Each skipped row now produces a
`WgerWorkoutOmission` in `summary.omissions`, retaining supplied source ID,
exercise ID, UTC timestamp, local day and reason. No catalog membership, session
ownership, target/rest link, duration or side is invented for skipped records.

| Reason | Status | Meaning |
| --- | --- | --- |
| `time_unsupported` | `unsupported` | TIME, including weighted holds, is not represented as a performed set. |
| `distance_unsupported` | `unsupported` | DISTANCE is not represented as a performed set. |
| `repetitions_missing` | `unavailable` | The required repetition value is absent; no activity amount is known. |
| `repetitions_nonpositive` | `unavailable` | Existing nonpositive-rep skip behavior; never measured zero work. |
| `outside_window` | `excluded` | A normalized repetition row falls outside the requested local window. |

Existing validation precedence is retained: ID/date/exercise checks precede skip
classification; missing repetitions precede unit resolution; unsupported units
are skipped before load/RIR validation. An unsupported row outside the window
retains its unsupported reason and day; it does not reduce in-window coverage.
Unknown units or malformed accepted rows still fail the whole import before
reconciliation. Failures have unavailable evidence, not an empty success.

`result.repetition_evidence_status` is deliberately narrow: `available` means
accepted repetitions with no in-window omissions; `partial` means accepted reps
plus in-window omissions; `unavailable` means only in-window omissions, failure,
or a legacy skip-count summary with no matching omission records; `empty` means
no accepted repetition rows and no in-window omissions. Dry-run coverage describes
normalization, never persistence. Even `empty` is not a claim of zero total
training, complete provider history, source ownership or observed side semantics.

**14/15 must persist and carry availability/provenance before using this as scoped
evidence.** Current omissions are in memory only; there is no historical backfill
or raw archive. Accepted rows alone, `stored=0`, Wger `ok`, a successful refresh,
or an old summary lacking omissions cannot prove no activity. Null external load
is unknown, not zero; known zero external load is not zero bodyweight work.
Reconstructed set numbers are not prescribed sets or side identity. UUID catalog
rules do not retroactively make an observed count per-side or a hold duration.

The global empty-window deletion and derived refresh remain existing risks;
W02 does not claim to fix them. All second-account activation gates stay closed.
API v2/2.5.0 schema and pinned 2.5 source remain the evidence baseline; deployed
release, computed rounding/schedules, time/side UI logging and provider acceptance
remain unverified. See [the W02 handoff](refactor_handoffs/W02.md) for exact checks.
