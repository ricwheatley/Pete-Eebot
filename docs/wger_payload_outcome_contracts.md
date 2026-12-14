> Historical design record. For current strength sources and operations, see [JEFIT operations](jefit_read_operator.md).

# Wger payload and outcome characterization (W01)

[W05](profile_rest.md) supersedes the historical week-only rest policy below.
The W01 characterization remains applicable to legacy rows.

Recorded 2026-09-06 against Pete-Eebot `0946689`. This is an evidence baseline,
not a change to provider output or a claim that performance/ownership work is
complete. [The delivery plan](refactor_delivery_plan.md) owns sequencing;
[authority contracts](profile_authority_contracts.md) remain in force.

W02 supersedes only the metadata/omission gaps described below: see
[exercise performance contracts](exercise_performance_contracts.md). UUID rules
and canonical target validation now exist; imported skips carry transient
per-row reasons and repetition-window coverage. Accepted rows, provider requests,
global reconciliation and derived refresh behavior remain unchanged. This W01
record describes the original characterization; it is not a claim that W02
implemented timed/side import/export or durable evidence ownership.

13a now supersedes the global client-construction gap described in this historical
evidence baseline: [provider connection contracts](provider_connection_contracts.md)
record immutable profile/account/server selection, timezone binding and the
execution gate. Wger account identity remains operator-attested, not discovered
from names or the user-profile response. At that stage, export mappings/replacement
and global reconciliation remained 13b/14 work; W01 wire semantics are unchanged.

13b supersedes the export findings below: [connection-owned export contracts](wger_export_contracts.md)
now define plan-owner selection, immutable intent/request/object state, UUID catalog
readback, verified promotion and owned cleanup. Null plans cannot export and the old
unscoped DAL export ports are retired; their rows remain historical. No name/date
lookup or automatic POST retry is used by operational export. Raw-resource verification
is synthetic-tested, not deployed/computed provider certification. The remaining
sections preserve W01's original characterization; global reconciliation remains 14.

14 now supersedes the global reconciliation and managed-input findings in this
historical record: [owned evidence contracts](wger_evidence_contracts.md) define
source/table-scoped keys, durable raw/omitted/window evidence, catalog UUID checks,
leased assessment/calibration and historical owned-result/TM quarantine. Unbound
normalization fixtures preserve W01's wire characterization; real owned persistence
rejects duplicate/non-numeric IDs and incomplete pages. Provider output and the
pinned baseline remain unchanged. Remaining derived consumers belong to 15.

## Supported contract and evidence levels

The evidenced local compatibility target is **Wger REST API v2, the checked-in
2.5.0 schema and upstream release tag 2.5**. API namespace v2 is not a server
release pin. No exact deployed server release, broad supported version range,
or automatic capability negotiation is established. Do not describe this as
live-certified 2.5 support or assume all later v2 releases have identical IDs.

| Evidence | Provenance and limits |
| --- | --- |
| Checked-in provider schema | [wger_openapi.yaml](wger_openapi.yaml), OpenAPI 3.0.3, `info.version: 2.5.0`, `/api/v2/` paths; last changed in `f00a760` (`openapi alignment`). SHA256 with LF `b8b69fc9904210e972f7b7644145a27912ebcb986403ca4105f8de86e654c516`, with CRLF `3f8082a5684b6e6670f205d95ca53846b1957122121824b846a91ad8c1544935`. Original download URL/date/server provenance is unrecorded. |
| Provider source inspected | Official [release 2.5](https://github.com/wger-project/wger/releases/tag/2.5), resolving to commit `c1fca6bdf77d8ed80048d1b73a8da80cf36ee751` via GitHub on the date above. Pinned source links below substantiate identity, defaults and ownership. Reading public source is provider-documented evidence, not executing the provider. |
| Local execution | [Synthetic fixtures](../tests/fixtures/wger/README.md) and [22 contract cases](../tests/infrastructure/test_wger_payload_outcome_contract.py), plus existing ingestion/export/replacement/URL-policy contracts. Real application/client/DAL methods run with application-owned HTTP/database ports replaced. No remote response acceptance, Django execution or PostgreSQL constraint proof is implied. |
| Configured target | `config/config.py` and Postman environment default to `https://wger.de/api/v2`; URL policy normalizes same-origin API paths. Configuration permits a different server. `ping()` reads routines, not version/capabilities/account identity. W01 did not read local secrets or contact the configured account. |
| Live verification | **None.** No authenticated read, write, provider account mutation, mobile/UI check, computed routine readback or server/database test was performed. Public documentation/GitHub GETs were the only external evidence retrieval. |

The [stable routine guide](https://wger.readthedocs.io/en/stable/api/routines.html)
describes iterations and computed display/gym endpoints, but its prose says
routine names allow 50 characters. Both our snapshot and the pinned
[Routine model](https://github.com/wger-project/wger/blob/c1fca6bdf77d8ed80048d1b73a8da80cf36ee751/wger/manager/models/routine.py)
specify 25. Keep the local 25-character gate. Moving `stable`/`latest` documents
alone must not silently upgrade this compatibility baseline.

## Identity and uniqueness boundaries

| Object | Provider evidence | Current local boundary / prerequisite |
| --- | --- | --- |
| Exercise | Integer `id` for API relations; separate UUID. The [Exercise model](https://github.com/wger-project/wger/blob/c1fca6bdf77d8ed80048d1b73a8da80cf36ee751/wger/exercises/models/base.py) explicitly uses UUID for identity across installations. | `wger_exercise.id` is the global local PK, UUID is unique. Catalog upsert conflicts on integer ID. All plan/exercise references and hard-coded pools use integer IDs. Another server's integer 615 need not be the same exercise. W02 must bind semantics to stable catalog identity; 13a must preserve server-specific ID mapping. |
| Translation | Its own integer ID and UUID; `exercise` is the base exercise FK, language/name are presentation. | Catalog sync selects English language 2, stores base ID/UUID and a display name. `ensure_custom_exercise` returns the translation's `exercise`, not translation ID, but finds the first exact normalized name/language match and may patch its description. Duplicate display names are possible; this is not a safe metadata/ownership key. |
| Routine, day, slot, entry, config | Integer model PKs; owner follows routine user for nested objects. Routine name/start are fields, not unique identity. | Routine name is `Pete-E Week YYYY-MM-DD` for every plan/profile. First matching name/start on first response page wins; no ambiguity/public/owner check or pagination. Never use the name to authorize deletion. |
| WorkoutLog | Snapshot integer `id`; [log model](https://github.com/wger-project/wger/blob/c1fca6bdf77d8ed80048d1b73a8da80cf36ee751/wger/manager/models/log.py) has user ownership and ordinary Django model PK, not a UUID field. | Stringifies ID; rejects duplicate **accepted in-window** IDs even across exercises/sessions. Legacy string/UUID fake tests and the migration's UUID comment describe permissive local storage, not evidence of provider UUID IDs in 2.5. |
| WorkoutSession | Integer PK; [session model](https://github.com/wger-project/wger/blob/c1fca6bdf77d8ed80048d1b73a8da80cf36ee751/wger/manager/models/session.py) declares `(date,user,routine)` uniqueness; nullable routine and database null semantics prevent treating this as universal one-session-per-day identity. | Retains only the log's session ID as text. Set numbering groups `(local day, exercise)` across sessions/routines. Session metadata and prescription links are not imported. |

Inference from those models: numeric PK uniqueness is per resource table within
one provider database/installation, not per athlete, date, or across servers.
The same integer may identify different resource types or objects on different
servers. Account authority is a separate boundary even where PKs are globally
unique within one installation. Normal log/session endpoints filter on requester
user; the [2.5 viewsets](https://github.com/wger-project/wger/blob/c1fca6bdf77d8ed80048d1b73a8da80cf36ee751/wger/manager/api/views.py)
also allow public routines (and a trainer session identity in routine listing).
An object being visible in search is not proof that it is the account's routine.

13a/13b/14 must carry durable connection/account plus server identity and resource
type into mappings, credentials, checkpoints and writes. Prefer durable source
identity over credential fingerprints; finalize schema/cardinality/reconnect
policy in 13a. A namespaced storage key is not itself authorization. Do not
assume numeric IDs survive server replacement/restore, account transfer or
reconnection; these lifecycle policies and deployed identity discovery remain
unverified/unresolved. W01 does not activate another account.

## Routine, set, unit and rest contracts

Provider hierarchy: Routine -> Day -> Slot -> SlotEntry -> config records.
Each local exercise row produces one slot and entry; `sets=3` is one sets-config
value, not three entry writes. The local client posts `slot`, base `exercise`,
`order`, optional `type` and comment; `warmup` is a supported type. Comments are
truncated to 200 characters on slots and 100 on entries. Left/right are not
explicit fields in the snapshot's SlotEntry or WorkoutLog schema.

Each config request carries `slot_entry`, `iteration`, `value`, `operation=r`,
`step=na`, `repeat=false`. Export always supplies iteration 1. Sets/rest serialize
as integers, weight/reps/RIR as decimal strings. Responses are discarded.
Replacement (`r`) values establish the config from that iteration; an iteration
is a pass through the routine days, not an individual performed set. The client
does not send progression requirements or max configs.

The [SlotEntry model](https://github.com/wger-project/wger/blob/c1fca6bdf77d8ed80048d1b73a8da80cf36ee751/wger/manager/models/slot_entry.py)
defaults units to repetitions/kg and inherits rounding from the account's user
profile on creation. Pete-E sends no explicit unit or rounding. Consequently
serialized `33.0` is proven; provider-computed/displayed 33 kg is **not** proven.
The API's `repetition_unit` on entries is singular; logs use `repetitions_unit`.
Do not confuse an entry type such as `iso` with a duration unit.

The snapshot RepetitionUnit distinguishes REPETITIONS/TIME/DISTANCE with a
multiplier to seconds/metres. The [2.5 constants](https://github.com/wger-project/wger/blob/c1fca6bdf77d8ed80048d1b73a8da80cf36ee751/wger/manager/consts.py)
include repetitions 1, seconds 3, minutes 4, kilometres 6 and kg/lb 1/2.
These are provider seed values, not new application constants: import looks up
unit catalogs and the remapped-ID test proves that behavior. Additional weight
units (e.g. speed) are possible upstream; local positive-load import handles only
kg/lb. Unit names without `unit_type` have a narrow English alias compatibility
path; do not assume localized names or failure/max-reps labels work everywhere.

[RestConfig](https://github.com/wger-project/wger/blob/c1fca6bdf77d8ed80048d1b73a8da80cf36ee751/wger/manager/models/rest_config.py)
uses integer seconds, 0-1800. Current local role/week policy is:

| Week | Main (including first three warm-up entries) | Assistance | Core |
| --- | --- | --- | --- |
| 1 | 150 | 75 | 45 |
| 2 | 165 | 90 | 60 |
| 3 | 180 | 105 | 75 |
| 4 | 90 | 60 | 45 |

`_annotate_week_payload` overwrites an entry's existing rest with this policy;
there is no profile/exercise override. Cardio/stretch take an early comment-only
annotation branch. Stretch config writing skips sets/reps/RIR/rest (weight, if
present, is sent first). Warm-up designation does not reduce rest. W05 owns the
replacement precedence policy.

The exporter creates only supplied days and embeds dates in names. It does not
send rest-day placeholders, `fit_in_week`, `need_logs_to_advance`, or query
`date-sequence-gym`/`date-sequence-display`. A Wednesday label therefore does not
prove a Wednesday computed workout schedule. Schedule advancement, rounding,
session linkage and UI logging require later provider execution/readback proof.

## Imported outcomes and omissions

`get_workout_logs` uses `/workoutlog/`, ordered `date,id`, limit 200 and a local
midnight-to-next-midnight UTC interval (`date__gte`, `date__lt`). These filter
operators exist in the pinned [filterset](https://github.com/wger-project/wger/blob/c1fca6bdf77d8ed80048d1b73a8da80cf36ee751/wger/manager/api/filtersets.py).
The code comment calling 200 a provider maximum is unverified. Existing tests
cover DST and inclusive dates, same-origin pagination, duplicate preservation,
cycle/page guards and rejected redirects. The ingestor rechecks local dates.
An explicitly supplied ingestor timezone can differ from the client's global
timezone; 13a/16 must resolve this through a stable source/profile policy.

| Input / condition | Locally tested or inspected behavior |
| --- | --- |
| Positive integral repetitions | Accepted. Null/missing repetition unit defaults to repetitions. Actual RIR allowed 0-10 locally; this is not a promise every such value passes provider validation. |
| Weight | lb -> kg using 0.45359237, quantized to 0.001 kg; kg also quantized. Null stays unknown; zero stays zero without requiring a known unit. Positive missing/unknown unit, negative or nonfinite load fails. |
| TIME, DISTANCE, missing/nonpositive repetitions | Skipped; duration/multiplier/distance are not retained. Weighted holds are skipped too. No per-reason unsupported evidence record exists. |
| Unknown repetition unit, fractional reps, malformed ID/date/exercise or RIR | Entire ingest fails before reconciliation; error result has no summary. Identity/date/exercise validation occurs before skip classification and normalization before window filtering. |
| Identity and order | Retains source/session text IDs, UTC timestamp, local day, exercise ID, reps, kg, RIR. Generates set numbers sorted by day/exercise/timestamp/session/source ID; text IDs `10` and `2` sort lexically on ties. Numbers are local reconstruction, not prescribed set or side identity. |
| Lost source fields | routine, iteration, slot_entry, next_log, repetition/weight unit and original weight, all target fields and actual/target rest. No raw log archive in this path. Session notes/impression/start/end/day are not fetched. |
| Empty/all-skipped import | Success, Wger `ok`, accepted/stored zero, skipped count only; still calls reconcile with empty list. Cannot distinguish no training from unsupported training in derived evidence. |
| Dry-run | Validates catalog presence only for accepted exercise IDs, stores nothing, does not refresh derived views. An all-timed missing-catalog exercise is never validated. |
| Unknown accepted exercise | DAL rejects before deletion; catalog sync may omit non-English/nonstandard-equipment exercises. A valid provider log is not necessarily importable after catalog refresh. |

The golden import contains ten synthetic logs: four accepted, six skipped,
45.359 kg from 100 lb, zero versus null load, separate sessions on the same
exercise/day, 30-second hold, one-minute weighted hold, distance, absent/zero
reps and an out-of-local-window timestamp. It intentionally does not manufacture
side data absent from the provider response contract.

## Persistence and export failure boundaries

SQL inspection/captured DAL calls (not fresh PostgreSQL execution) establish:

- `wger_logs` has unique `(date, exercise_id, set_number)` and partial global
  unique `wger_log_id`; neither includes owner/source. `reconcile_wger_logs`
  validates accepted exercises, deletes **every row in the inclusive date
  window**, then inserts in one connection transaction, including empty windows.
  Other sources and null history have no protection. `save_wger_log` remains a
  legacy date/exercise/set upsert; no production caller was found.
- A source log moving outside a previously reconciled window can leave an old
  row conflicting with the global ID on a later insert. Recovery/overlap policy
  needs 14 and disposable PostgreSQL proof. Session grouping cannot be used to
  reconstruct ownership or performance sides.
- Export skip uses any ledger row for `(plan_id,week_number)`. Checksum includes
  plan/week/sorted payload, excluding routine/response/server/account. Equal
  payload with a new routine ID hits `ON CONFLICT ... DO NOTHING`; the stored
  mapping can remain stale. Payload and API trace are diagnostics, not durable
  connection authority or an intent ledger.
- Real WgerClient supports staged publishing for force/replacement: create
  staging, write days/configs, verify local trace counts/entry IDs, delete old
  routine, promote staging, then record export. This does not read back configs
  or calculated prescriptions. Write failure attempts staging cleanup; old
  delete failure attempts staging cleanup; promotion failure retains staging
  after old deletion. A crash, lost POST response/retry, cleanup failure, failed
  promotion or ledger failure can leave unrecorded remote outcomes. 13b owns
  durable intent/mappings, authorized cleanup and retry reconciliation.
- Older clients lacking staging methods use day deletion with a fallback routine
  on general force-export cleanup failure; strict stored-week replacement does
  not make that fallback. The actual WgerClient takes staging. Stored replacement
  bypasses readiness and plan writes, but profile-aware local selection still
  uses the single globally configured remote account.

The export fixture proves current mismatches: 33 kg passes without equipment
validation; a 30-second hint with `reps=30` emits repetitions and no time unit;
a per-side hint creates one entry without distinct side logging. Removing fake
reps from the duration row fails validation. Bodyweight zero/null loads are
already accepted where no percentage prescription is present; percentage-based
rows require positive load. W02 must preserve this compatibility intentionally,
not impose a universal positive-external-weight rule. W03/W04 own actual load
normalization and end-to-end duration/laterality/bodyweight semantics.

## Consumer audit and prerequisite conclusions

Search included all `pete_e`, `scripts`, `tests` and migrations for Wger client,
export/import types and methods, `wger_logs`, `wger_export_log`, `load_lift_log`,
`actual_muscle_volume`, and their reader/refresh callers.

| Consumer family | Actual callers / responsibility |
| --- | --- |
| Construction/auth/catalog | `application/composition.py`, `infrastructure/di_container.py`, `catalog_sync.py`, `wger_sync.py`, CLI catalog sync and `scripts/sync_wger_catalog.py`; `cli/status.py` ping. One settings client; Token preferred over JWT; no durable account binding. 13a. |
| Import and refresh | `application/wger_workout_sync.py`, `cli/messenger.py::wger_sync`, `domain/daily_sync.py`, orchestrator weekly review and repair. Successful sync refreshes daily summaries/actual volume; post-store refresh failure reports Wger ok/Database failed, not a rolled-back import. 13a/14/15/16. |
| Export | `services.py::WgerExportService`, `wger_sender.py::push_week` compatibility wrapper, `plan_generation.py`, orchestrator weekly/morning updates, `wger_week_replacement.py`, web replacement callback; plan generation script. Shared client/ledger and date-derived routine name. 13b; 16 durable command target. Sender flatten/checksum helpers have no production consumer outside their definitions. |
| Catalog-to-payload | `mappers/plan_mapper.py`, `mappers/wger_mapper.py`, `schedule_rules.py`, `prescription_validation.py`, DAL catalog/programming metadata/pool readers and plan rows. W02 stable performance metadata; W03 equipment; W04 semantic mapping; W05 rest. |
| Raw strength evidence | `strength_test.py` managed assessment, `progression_service.py`, `domain/lift_log.py`; DAL lift logs, difficulty/cap evidence, `get_recent_strength_workouts` and global strength queries. The recent-strength method is referenced by `DataAccessLayer.get_recent_strength_workload` and the coordinator's currently unwired `ContextAssembler`; it is withheld from public profile reports under 12. 14 must scope before assessment and audit ambiguous previously-derived results/TMs; 17b owns assembler wiring. |
| Derived/read models | DAL `actual_muscle_volume`, global strength history/overview, difficulty evidence, mixed summaries/warehouse SQL; `validation_service.py` adherence and `profile_health.py` trusted global-strength joins feed scheduled readiness/reporting. 15 scopes facts; 18 retires compatibility. Profile-facing construction continues to withhold strength under 12. |
| Peripheral Wger consumer | `scripts/export_wger_ingredients.py` and Postman use ingredient endpoints/shared URL policy, not workout evidence/export. No ownership claim transferred from this catalog tooling. |

W02 may proceed: define performance kind, canonical units, laterality and rep
interpretation linked to existing catalog identity (UUID plus current provider
ID mapping), explicit unknown/unsupported metadata and compatibility validation.
The upstream response does not label left/right; names/comments cannot establish
side semantics. The metadata representation/default/backfill strategy remains a
W02 design choice. Do not fabricate historical duration or side outcomes.

13a must decide durable account identity discovery, cardinality, disconnect,
reconnect and retention. 13b must replace name-based authority and incomplete
export state. 14 must scope reconciliation, keys, raw outcomes and assessments;
15 must distinguish unsupported/unavailable evidence from measured zero before
aggregation. PostgreSQL and provider-contract proofs belong in each changing
deliverable, not solely W06. All second-account gates remain closed. See [17b](unified_global_planner.md) for the subsequent changes to generated sets and run instructions. No live release or UI uncertainty blocks the bounded offline W02 metadata
work; it does block claiming deployed end-to-end semantics are verified.
