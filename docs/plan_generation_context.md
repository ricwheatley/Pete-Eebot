> Historical design record. For current strength sources and operations, see [JEFIT operations](jefit_read_operator.md).

# Plan generation context v1 and v2

[17a](refactor_handoffs/17a.md) extends the immutable
[PlanGenerationContext](../pete_e/domain/plan_generation_context.py).
It describes the inputs supplied to the existing planners. A snapshot records
what was read. It cannot authenticate a caller, assign ownership or certify a
workout outcome.

## Generation paths

[Composition](../pete_e/application/composition.py) supplies the same
[assembler](../pete_e/application/plan_generation_context.py) to DI, directly
constructed PlanService instances and the episode service. The public
`LegacyPlanGenerationContextAssembler` name is retained for compatibility.
One assembly path serves scripts, orchestrator, manual commands, scheduled
rollover, managed assessment and subsequent blocks. Managed blocks read a fresh
snapshot after the linked assessment evaluation. Existing episode prescriptions
are retained.

[PlanService](../pete_e/application/services.py) checks start date, managed
owner, current command identity and calendar before adapting a snapshot to
either factory method. Mutable copies isolate the planner from the frozen
inputs. A saved command plan receipt still takes precedence over regeneration.
Both loaded plans require four positive finite training maxima. The
`loaded_plan` capability describes this input check alone. Plan validation,
live authority checks, locks and save ownership still apply. A persisted snapshot requires a matching command or explicit managed
owner to save. It cannot write a null plan or grant authority by itself.

## Authority and compatibility

| Selection | Calendar and health/running access | Goals and maxima |
| --- | --- | --- |
| command | Exact authorized profile, retained local day and IANA zone, owned rows only | Complete owned goal or unavailable empty goal. Owned maxima only |
| aggregate | Exact episode profile even after a default change, profile zone | Owned goal or unavailable, owned maxima only |
| default | Active persisted default resolved once, profile zone | Same precedence as aggregate |
| settings | No persisted default or legacy adapter without a repository, settings zone, null-owned rows only | Settings goal and null-owned maxima |

A failed profile lookup aborts. Missing command authority cannot select another
lane. [Command execution](profile_command_contracts.md) retains the actor,
sources, plan and recipients. Its runtime ID prevents cross-command reuse and
is excluded from the coaching document. A supplied profile ID alone does not
authorize a read.

[Delivery 18](compatibility_retirement.md) uses `observation_scope=owned_only`
for every persisted selection and `null_only` for settings. Old snapshot
diagnostics retain their original scope and digest. Apple and Withings queries
filter each source before aggregation, even for sparse metrics. Structured Apple
workouts retain distinct UUIDs even on the same day and timestamp. There is no
retry through global summaries, workout lists or strength history.

The shared RunningGoalResolver uses the entire persisted row including nulls.
Only settings identity reads the settings goal. Production reads
each TM value and its assessment UUID together under the existing Wger source
lease. [Revision checks](scoped_strength_facts.md) protect the historical
assessment independently of its age. No quarantined, stale or null-owned
fallback is eligible for a persisted profile. Older owned-only adapter ports
lack assessment receipts and are marked as compatibility inputs. Conflicting
ownership labels are excluded. No bootstrap or owned target repair is added.

## Calendar and interpretation

`generation_date` is the requested plan start. Health and running share 180
inclusive calendar days ending the day before that start. For commands the
earlier of plan start and retained command day anchors the window, excluding
partial and future command days. No host clock is consulted. The health reader
can read six earlier days for its existing body-age derivation. Those rows are
excluded from the result. Apple timestamped metrics use the same named zone
for both midnight boundaries and grouping. Stored date summaries and timezone-
naive Workout timestamps keep their recorded calendar dates. Their original
offsets cannot be recovered. Goals and TMs are current at assembly, outside
the history window. Separate reads do not promise one database transaction or
reconstruction of historical database state.

* Each source reports support, availability, count, detail and confidence.
  A successful empty observation read has status `empty` and count 0. A failed
  read is `unavailable` and an absent reader is `unsupported`, both with unknown
  count. All three project to sparse planner history. A measured zero remains
  a value. Null fields stay null. Row presence never establishes coverage of
  every metric, activity, completed repetitions or adherence.
* Age counts calendar days from the latest returned row to the inclusive
  cutoff. Ages 0–6 are `recent` and older rows are `stale`. This descriptive
  threshold leaves planner inputs intact. It is separate from the seven
  elapsed days since successful Wger observation used for operational strength
  eligibility. Exact import retries do not refresh that observation. Verified
  TMs use `revision_verified`, undated inputs `not_dated` and missing inputs
  `unknown`.
* Confidence describes the immediate read. It is `none` without input,
  `limited` for stale rows, settings values and TM compatibility adapters,
  and `direct` for other available reads. Confidence describes source availability and does not estimate physiological accuracy. A partial TM set can be available while
  loaded generation remains blocked.

## Serialization and operations

`serialize()` returns sensitive compact JSON with integer version 1, sorted
keys, retained sequence order, sorted sets, ISO dates and timestamps, UUID
strings and exact decimals as objects with a single `decimal` string. Nonfinite
numbers fail serialization. The SHA-256 hex digest of its UTF-8 bytes is
`snapshot_id`. It includes the stable profile reference, selection, calendar,
values, source summaries and assessment IDs. It identifies the input document,
not a job, plan, authorization token or guarantee of identical factory output.
Interpret fields by version. Treat unversioned plan metadata as historical
diagnostics and unknown versions as opaque. There is no hydration or replay
path from metadata.

Only `diagnostics()` plus the existing policy labels go into
`metadata.plan_generation_context`. No raw history, goal values, assessment
IDs or TM values are copied there. Protect even summaries as personal data.
No new tables, migration, backfill, credentials or configuration. Older
readers can ignore extra metadata. Roll back with the previous application
after draining workers. Existing receipts and generated plans remain.

## Coordinator evidence in 17b

The assembler now includes a frozen 14-day strength summary for the selected
profile, zone and observation cutoff through the leased scoped facts read.
The sensitive v1 document includes connection ID, group count, load status and
external volume. Its digest therefore changes with these inputs. Diagnostics
add the window length and status. Historical digests remain historical.
`coordinator_evidence=true` describes projection support even when all readings
are unavailable. Only four-week generation uses weekly coordination.
The [coordinator reference](unified_global_planner.md) defines the current
eligibility rules, defaults, effective changes and separate protected trace.
No extra discovery, provider fetch or authority comes from this capability.

## Deferred scope

Difficulty selection still uses scoped
[reported completion](strength_completion_contracts.md) and retained episode
assignments. Catalogue data remains shared. The Goal Portfolio, Athlete
Model/State, general Session aggregate, prescription/outcome linkage and
changes to calendar-based lifecycle progression remain separate work.

## J05 observed history v2

New assemblies for persisted profiles include a separate completed-history
window for the same 14 complete profile days as the strength summary.
Version 2 retains the v1 fields and meanings. Its canonical document also
includes `completed_history` with the scoped selection, evidence and proof.
Both latter values are null under the [current gates](jefit_evidence_contracts.md#j05-scoped-history).
Diagnostics add only `sources.completed_history` with source, status,
reason, freshness, coverage, workout count, start, cutoff and timezone.
The digest covers the new document. No proof, exercise or set enters metadata.

A context without this window retains the v1 bytes and digest rules, including
settings-only assembly. Never reinterpret a missing v1 field as an empty
workout list. No rewrite, hydration, replay, cutover or new coordinator input.
Only the leased Wger window can supply the existing strength proxy. Running,
health, readiness, training maxima, assessment and explicit completion retain
their existing inputs. Rollback leaves v2 metadata opaque to older readers.

## J06 fenced profiles

A new fenced snapshot keeps scoped health, running and goal inputs and
the v2 unavailable completed window. It has no usable strength load or
training maxima. Generation is separately prohibited. The dated Wger
prefix is for history only. Existing v1 and v2 bytes, hashes and retained
plans remain unchanged. Operational plan previews retain cardio rows only.
