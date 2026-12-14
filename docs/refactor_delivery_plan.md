> Historical design record. For current strength sources and operations, see [JEFIT operations](jefit_read_operator.md).

# Profile isolation and coaching refactor: working delivery plan

This is the working execution reference for the refactor after Stage 11. Each
delivery chat completes one bounded deliverable, records the verified result in
the repository, and leaves an opening prompt for the next chat. Conversation
history is supplementary; the code, this plan, and checked-in handoffs carry the
continuity.

Created: 2026-09-06. Reviewed baseline: `ea33ac3`.

## Start here

- **Register complete locally.** [W06](refactor_handoffs/W06.md) closes the
  PostgreSQL and synthetic provider gate. No further delivery is approved.
  Core decision isolation is verified locally for supported entry points.
  [Exceptions and cutover](compatibility_retirement.md) remain explicit.
  Additional Wger execution remains disabled. No live rollout is implied.
- Use [the current opening prompt](refactor_handoffs/next_prompt.md) to start the
  proposed decision review if authorized.
- Consult the [handoff records and template](refactor_handoffs/README.md) for
  completed results and the closeout format.
- This document owns delivery order, status, dependencies, and acceptance gates.
  Domain documents own detailed behaviour and must be updated alongside changes.
- Stage numbers after 11 are working identifiers introduced by this plan, not
  evidence that corresponding code already exists.

## Delivery protocol

### Opening a delivery chat

Fetch the branch named in the supplied prompt from origin and verify its
baseline before starting. Inspect Git state first and preserve unrelated work.
Use the verified tip as the base for a new delivery branch. A fresh checkout
may start on an older main. If verification fails, report the discrepancy and
stop before implementation.

1. Read applicable `AGENTS.md` instructions, this plan, the current opening
   prompt, and the preceding handoff records relevant to the deliverable.
2. Inspect `git status`, the current commit, and the actual implementation. Check
   whether work landed after the handoff. Do not overwrite unrelated changes or
   repeat completed work just because an older prompt asks for it.
3. Confirm prerequisites from code and recorded verification. State the bounded
   scope and any discrepancy briefly, then proceed with authorized work.
4. Use the acceptance criteria below to guide implementation and meaningful
   verification. Follow [testing.md](testing.md) and
   [schema_management.md](schema_management.md) for applicable checks.
5. Keep this plan current when discoveries change dependencies or scope. Record
   why a change was made; do not silently lower an acceptance criterion.

### Closing a delivery chat

Before the final response:

1. Review the final diff and verify the deliverable against its acceptance
   criteria. Report passed, failed, and unrun checks separately. A mocked provider
   contract is not a live-provider test; SQL inspection is not PostgreSQL proof.
2. Update relevant domain/operator documentation, this plan's status table and
   next-deliverable pointer, and the handoff index. Add a handoff record using the
   linked template, including decisions, evidence, remaining risks, and the next
   deliverable recommendation.
3. Commit only task-owned implementation, tests, documentation and handoff.
   Record the full commit SHA for the next prompt.
4. Write a self-contained `refactor_handoffs/next_prompt.md`. Name the repo,
   delivery branch, full SHA from step 3, next deliverable, prerequisites,
   relevant files, decisions, acceptance criteria, checks and this closeout
   protocol. Commit only the prompt in a final documentation commit. Tell the
   next chat to fetch the branch, verify that its tip has the named SHA as
   its sole parent and changes only the prompt, then start from that tip.
5. Leave each handoff ready for a fresh chat. The user authorizes pushing
   the task's delivery branch to origin for this purpose unless the current
   request says otherwise. Use a normal push and verify the exact remote
   branch SHA against local HEAD with `git ls-remote --heads origin`.
   Prefer a fresh branch if a name is already occupied. Never force-push.
   A verified branch suffices. No merge into main, deployment, provider
   mutation or coaching message is needed or authorized by this protocol.
6. Report the branch, implementation and verified tip SHAs, results, limits
   and outstanding issues. End with the complete copyable prompt matching
   the published file. Do not start the next deliverable. If publication or
   verification is blocked, explain why and identify the local commits.
   Do not claim a handoff is ready until the remote check succeeds.

If necessary information prevents completion, record `blocked` or `in_progress`,
explain the specific blocker, and leave a continuation prompt for the same
deliverable. Do not mark it complete or skip to dependent work. Optional external
verification can be deferred only when it is not a required acceptance gate and
the limitation is explicit.

### Status and changes to the plan

Use `planned`, `in_progress`, `blocked`, or `complete`. Each completed row links
to its handoff record. If a deliverable is too large for a coherent implementation
and review, split it into stable child IDs (for example `14.1`, `14.2`), with
separate acceptance criteria and dependencies. The parent completes only when all
required children complete. Do not renumber completed work.

Routine implementation choices and evidence-backed refinements should proceed
without repeated permission requests. A material change to product scope or an
unresolved policy choice must be surfaced explicitly. Preserve previous handoff
records; record superseding decisions in the new record and update this plan.

## Baseline findings: recheck against current code

Stages 1-11 provide substantial ownership and application boundaries for plans,
nutrition, health, running goals, managed strength episodes/results, and
structured running. They do not establish full multi-profile coaching isolation.

| Finding at the reviewed baseline | Evidence / implication |
| --- | --- |
| `/recent_workouts` accepts normal read sessions and returns unrestricted running and strength history. | `api_routes/metrics.py`; `application/api_services.py`. The existing profile helper still includes global strength. Reporting is an authorization boundary too. |
| Managed assessment verifies plan ownership but reads global lift logs. | `application/strength_test.py`; `infrastructure/postgres_dal.py::load_lift_log`. A profile-owned result does not prove ownership of its source evidence. |
| Managed training maxima fall back per lift to null-owned history. | `get_latest_training_maxes_for_profile`. This policy differs from the default-only legacy health/running policy. |
| Wger reconciliation deletes the entire requested date window. | `postgres_dal.py::reconcile_wger_logs`. Both deletion and insertion need source/owner isolation. |
| Wger export uses one account and a routine name based on week date. | `application/services.py`; `infrastructure/wger_client.py`. Export, replacement, remote IDs, and retries need connection ownership. |
| Apple ingestion uses HealthAutoExport files through Dropbox. | `infrastructure/apple_dropbox_client.py`. Account, folder and ingestion-state ownership matter; this is not an Apple OAuth integration. |
| Profile-facing reporting/readiness still combines global strength facts. | `application/profile_health.py`; validation's `actual_muscle_volume` reads; coach-state strength reporting. Audit all consumers, not just plan assembly. |
| API plan jobs check operator role but enqueue a command without an authorized profile target. | `api_routes/plan.py::run_pete_plan_async`. Requester ownership and athlete-target authority are separate. |
| Telegram and several time/date defaults remain global. | `infrastructure/telegram_client.py`; workflow and ingestion settings. Explicit-profile automation must route recipients and local dates correctly. |
| The unified coordinator already runs, but its evidence assembler is not supplied. | `domain/plan_factory.py`; `domain/unified_load_coordinator.py`. The production context currently falls back to baseline values. |
| Some coordinator changes do not reach the underlying prescription. | Constraints change candidate `volume_sets` or run `quality`; PlanFactory retains/projects the nested workout. A review reproduction changed candidate sets 6 to 4 while the workout retained 6, and moderate candidate quality retained the original quality-run wording. |
| Non-repetition Wger logs are currently skipped. | `infrastructure/wger_workout_ingestor.py`. Performance semantics affect imported outcomes and derived facts as well as exports. |

The 2026-09-06 review ran 67 relevant tests successfully across profile running,
health, context, authorization, coordinator fixtures, strength assessment, Wger
ingestion, and export. That review did not run live PostgreSQL or provider tests,
and the count is not an acceptance result for any future deliverable. Its small
planner reproduction was an investigative probe, not a committed regression test.

Stale statements were found in `multi_profile_migration_note.md`,
`unified_global_planner.md`, and `strength_programme_episodes.md`. Treat those
statements as documentation debt, not authority to restore global reads.

## Cross-cutting contracts

Deliverable 12 records the initial decisions in
[authority contracts and consumer audit](profile_authority_contracts.md). Subsequent
deliverables implement and refine them with evidence.

- **Authority:** distinguish authenticated requester, coached profile, owning
  aggregate, provider connection/account, and delivery recipient. An ID or
  diagnostic metadata is not proof of authorization.
- **Stable ownership:** resolve the target at the appropriate boundary and carry
  it through retries and downstream work. A changed default must not redirect an
  established connection, queued operation, or aggregate-owned workflow.
- **Legacy access:** explicitly define permitted null-owned lanes per data family.
  Do not copy another subsystem's fallback policy without considering its data.
  Do not infer historical ownership from dates, names, devices, or current default.
  Required compatibility must not be mistaken for complete isolation.
- **Connection identity:** distinguish durable provider account/source identity
  from credentials that can rotate. Define the supported account-to-profile
  cardinality; reject unsupported sharing or rebinding explicitly. Namespace
  remote IDs, checkpoints and idempotency by their actual provider uniqueness
  boundary. Reconnection must not silently reparent old data.
- **Evidence:** scope selection before aggregation. Record provenance, observation
  windows, and unavailable/unsupported inputs. Missing evidence is not zero work.
- **Coordination:** retain protection until the affected records and external
  resources are separated. Some account, token-refresh or warehouse operations
  may correctly require shared locks.
- **Prescription truth:** candidate decisions, persisted effective prescriptions,
  previews, traces and Wger output must agree. A changed diagnostic field alone
  does not implement a changed workout.

For applicable changes, verify overlapping dates across two profiles, wrong-owner
IDs, changed/deactivated defaults, null-owned history, retries and partial
failures. Database changes need disposable PostgreSQL proof of retained data,
constraints, idempotency, and ownership-safe writes/deletes. Extend tests with each
deliverable instead of deferring them to the final integration stage.

## Delivery register and default order

The original 12-18 sequence comprises seven workstreams, several of which need
multiple deliverables. This register separates the known large boundaries.
`W01` and `W02` move early because provider characterization and performance
metadata inform connection and evidence design. This is sequential chat delivery;
it does not require parallel agents.

| Order | ID | Deliverable | Prerequisites | Status | Quality-first model / reasoning | Record |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 12 | Close exposed reads and define authority contracts | Stage 11 baseline | complete | GPT-6 Astra / High | [12](refactor_handoffs/12.md) |
| 2 | W01 | Characterize Wger payload and outcome behaviour | 12 | complete | Astra / High | [W01](refactor_handoffs/W01.md) |
| 3 | W02 | Exercise performance metadata and validation | W01 | complete | Astra / High | [W02](refactor_handoffs/W02.md) |
| 4 | 13a | Profile-owned connections and ingestion sources | 12, W01, W02 | complete | Astra / XHigh design, High implementation | [13a](refactor_handoffs/13a.md) |
| 5 | 13b | Connection-owned Wger export and replacement | 13a | complete | Astra / XHigh | [13b](refactor_handoffs/13b.md) |
| 6 | 14 | Profile-owned Wger evidence and assessment inputs | 13a, 13b, W02 | complete | Astra / XHigh | [14](refactor_handoffs/14.md) |
| 7 | 15 | Scoped derived training facts and legacy TM policy | 14 | complete | Astra / High | [15](refactor_handoffs/15.md) |
| 8 | 16 | Explicit-profile jobs, delivery and coordination | 13b, 15 | complete | Astra / XHigh | [16](refactor_handoffs/16.md) |
| 9 | 17a | Versioned coaching context contract and implementation | 15, 16 | complete | Astra / XHigh design, High implementation | [17a](refactor_handoffs/17a.md) |
| 10 | 17b | Prescription propagation and coordinator evidence wiring | 17a | complete | Astra / XHigh | [17b](refactor_handoffs/17b.md) |
| 11 | 18 | Retire compatibility decision paths | 16, 17b | complete | Astra / High; XHigh final review | [18](refactor_handoffs/18.md) |
| 12 | W03 | Profile equipment and achievable loads | W02, 13a, 17b | complete | Astra / High | [W03](refactor_handoffs/W03.md) |
| 13 | W04 | Laterality, duration and body-weight import/export semantics | W03, 14, 15, 17b | complete | Astra / XHigh | [W04](refactor_handoffs/W04.md) |
| 14 | W05 | Profile rest policies | W03, W04 | complete | Astra / Medium | [W05](refactor_handoffs/W05.md) |
| 15 | W06 | Complete integrated PostgreSQL/provider contract coverage | W04, W05 | complete | Astra / High | [W06](refactor_handoffs/W06.md) |

The table specifies the default execution order, not an immutable technical DAG.
W03/W05 and the bounded prescription-propagation fix may move earlier if their
contracts are settled. Record any reorder and update the current opening prompt.
The 13a-14 sequence is one coordinated rollout boundary: **do not enable a second
Wger connection until reconciliation, remote-ID handling, exports and consumers
are ready for it**. A schema foundation is not permission to activate an unsafe
multi-account path.

Model settings are planning recommendations dated 2026-09-06, not tested optima or
account-availability guarantees. For cost balance, GPT-5.6 Sol / High can implement
bounded tasks after contract agreement, with Astra / XHigh reviewing ownership,
migration and concurrency. Documentation-only edits need Sol / Medium. Reserve
Max for specific unresolved problems. Recheck available models when needed:
[Astra](https://developers.openai.com/api/docs/models/gpt-6-astra) and
[Sol](https://developers.openai.com/api/docs/models/gpt-5.6-sol).

## Core deliverables

### 12: Close exposed reads and define authority contracts

Scope: authorize `/recent_workouts` at the application boundary, close global
strength disclosure in that response, audit user-facing commands and reports,
record the cross-cutting contracts, and correct stale migration/planner docs.

Acceptance:

- Running follows the established principal/profile authorization and legacy
  eligibility rules, including direct application calls and indistinguishable
  missing/unauthorized profile errors.
- No profile-facing workout response uses global strength as a substitute for
  scoped evidence. Until 14/15 provide that evidence, use an explicit unavailable
  representation preserving useful response compatibility.
- Any retained unrestricted diagnostic has an explicit global-data permission or
  is a trusted local-only diagnostic. Ordinary operator role alone is not treated
  as assignment-independent profile authority.
- Inventory command-target gaps and other global report consumers. Close immediate
  unauthorized access with a documented policy; carry full job target propagation
  into 16. Do not implement a second, temporary job system.
- Record initial authority, legacy, connection and rollout decisions, including
  unresolved choices and which deliverable owns them. Confirm plan numbering and
  documentation reflect scoped health/running and still-global strength facts.

Start with `api_routes/metrics.py`, `api_routes/dependencies.py`,
`application/api_services.py`, `api_routes/plan.py`, `application/profile_service.py`,
and the profile authorization/structured-running tests. This stage does not
implement Wger evidence ownership or change coaching algorithms.

### 13a: Profile-owned connections and ingestion sources

Scope: explicit connection/source ownership and client construction for Withings,
Dropbox HealthAutoExport and Wger; credential lifecycle and ingestion-state scope.

Acceptance:

- Existing configured sources receive an explicit supported binding without
  guessed historical ownership. New ingestion derives its target from that binding.
- Withings token rotation/storage and Dropbox source folders/checkpoints cannot
  cross connections or follow a changed default. Wger client construction selects
  the correct account; unsupported multi-account execution remains gated until 14.
- Profile authorization, account cardinality, disconnect/reconnect behaviour,
  secret handling and source identity are documented and tested.
- Existing single-user operation has a tested transition path. Scoped failures
  never retry with unrelated global credentials or a different/null owner.

Start with `application/composition.py`, `domain/daily_sync.py`, provider clients,
token storage, Apple ingestion coordination, and migration contracts.

13a implementation and supported transition are recorded in
[provider connection contracts](provider_connection_contracts.md). The immutable
legacy Wger slot is the only executable account; registration of additional
connections does not activate them. Account identity is operator-attested for
Wger, while Dropbox verifies account/namespace/folder IDs and Withings retains
OAuth userid. One lifetime connection per provider/profile is supported.

### 13b: Connection-owned Wger export and replacement

Scope: use plan ownership to select the export connection; persist authoritative
remote mappings and isolate replacement, cleanup, export ledgers and retries.

Acceptance:

- Two profiles exporting the same week cannot reuse or delete each other's remote
  routine. Names and dates alone do not establish remote-object authority.
- Idempotency and export-state checks include the correct connection identity.
  A recorded routine ID cannot silently refer to a different server/account.
- Staging, verification, promotion and cleanup preserve ownership across failures;
  retries reconcile recorded partial outcomes without unsafe deletion.
- Existing supported export/replacement behaviour remains covered by contracts.

Start with `application/services.py::WgerExportService`, `wger_week_replacement.py`,
`wger_sender.py`, `infrastructure/wger_client.py`, and export persistence/tests.

13b implementation and transition are recorded in
[connection-owned export contracts](wger_export_contracts.md). Persisted plan
ownership selects the immutable source; null plans are export-ineligible and old
export rows are retained without remote authority. Durable intents, single-attempt
write journals, UUID catalog checks, acknowledged installation/table-scoped IDs,
verified promotion and owned cleanup replace name-based reuse. Unknown root create
outcomes remain blocked for provenance review; exact-ID staging abort is supported.
The second-account execution gate stays closed; 14/15 retain evidence/consumer work.

### 14: Profile-owned Wger evidence and assessment inputs

Scope: source-owned logs/session evidence, keys, reconciliation and lift-history
reads; carry authoritative evidence into managed assessment and calibration.

Acceptance:

- Reconciliation only replaces its authorized connection/source window, including
  empty imports. Other profiles, sources and legacy rows remain intact.
- Remote-ID uniqueness follows the provider contract established in W01/13a;
  overlapping dates, exercises, set numbers and provider IDs are tested.
- Managed assessment reads only authorized evidence before writing profile-owned
  results/TMs. Known IDs, dates or plan metadata cannot grant evidence ownership.
- Historical ambiguous rows are not reparented by inference. Audit already-derived
  managed results/TMs for ambiguous source provenance and define a safe retention,
  invalidation or recomputation policy; fixing future reads alone is insufficient.
- PostgreSQL migration/retry coverage proves constraints and retained data.
  Account activation remains gated until all required read/write paths are safe.

Start with `domain/wger_workouts.py`, `wger_workout_ingestor.py`,
`postgres_dal.py::reconcile_wger_logs`, `load_lift_log`, `application/strength_test.py`,
and profile-strength integration tests. Preserve W02 semantics when designing keys
and outcomes; do not claim timed/lateral outcome support before W04 implements it.

14 implementation and transition are recorded in [source-owned evidence contracts](wger_evidence_contracts.md).
New imports retain raw/omitted evidence and source-local coverage separately from
legacy `wger_logs`; current pointers and session/log keys are installation/table/
source scoped. Managed assessment/calibration use leased plan-owner evidence,
verified exercise UUIDs and atomic owned result/TM provenance. All pre-14 owned
results/TMs are retained/quarantined; unverified owned TMs are excluded without
changing null-TM eligibility. New observations do not feed legacy derived views.
Additional-account execution and public strength remain disabled pending applicable
consumer gates. No 15 or 17b algorithms/wiring are implied by this boundary.

### 15: Scoped derived training facts and legacy TM policy

Scope: workload, actual/planned volume comparisons, adherence, difficulty unlock
state and all consumers; resolve TM fallback before claiming decision isolation.

Acceptance:

- Filter evidence by authority before aggregation. Profile plans and actuals use
  compatible ownership and observation windows; coincident dates are not linkage.
- Readiness, progression, calibration, context assembly, coach state, health-shaped
  reports and messaging consume scoped strength facts without global fallback.
- Personal exercise difficulty/unlock state is scoped; shared exercise catalogue
  metadata remains shared where appropriate.
- Null-owned TM eligibility is explicit and tested, including a new non-default
  profile with no owned maximum. Identify and settle any other compatibility path
  that still permits another athlete's personal facts into decisions.
- Unknown, stale and unsupported outcomes are distinguishable from no activity;
  do not silently count skipped timed logs as non-adherence.

Start with `postgres_dal.py`, `actual_muscle_volume`, `application/profile_health.py`,
`validation_service.py`, progression/calibration services, and difficulty queries.

2026-09-10 completion: [scoped strength facts](scoped_strength_facts.md) implement
leased source/window selection, compatible volume proxies, explicit availability,
profile consumers and revision-verified TMs. No persisted profile may use null-owned
TMs, including after a profile-lookup failure. [Reported completion](strength_completion_contracts.md)
now supplies exact owned prescription assertions through a local operator workflow;
separate scoped Wger observations supply training history/performance. Existing
numerical unlock thresholds remain, with immutable reports/grants, corrections,
source/profile locks and explicit reassessment after changed input revisions.
Global state stays retained and excluded. Cap 2 is now the unavailable fallback of
functional scoped state; it is no longer a substitute for the acceptance criterion.
Existing episode prescriptions remain stable. Unsupported owned repair rejects
before Wger sync; missing owned maxima still block both loaded generators, including
onboarding assessment. No arbitrary bootstrap or transactional owned repair is
provided. These reviewed limits do not permit null-TM fallback. All 15 acceptance
gates have local contract/PostgreSQL evidence; 16 may proceed separately. Live
provider identity/behavior and production rollout remain unverified.

### 16: Explicit-profile jobs, delivery and coordination

Scope: authenticated command targets, durable jobs/retries, scheduled enumeration,
recipient routing, profile-local dates and locks protecting actual resources.

Acceptance:

- Authorize the target before enqueueing and persist enough identity to avoid
  default re-resolution. Define execution-time handling for revoked authorization,
  inactive profiles or disconnected sources; never redirect the work.
- CLI, browser/API, scheduled and Telegram paths obey the same target contract.
  Job visibility/requester identity does not substitute for target authority.
- Delivery maps to explicit authorized recipients and profile time zones. Test
  changed defaults and retry/deduplication across local-date boundaries.
- Independent profile operations can proceed where resources allow; same-aggregate
  or same-connection conflicts remain protected across workers/processes.
- Retain any correctly shared provider, token, warehouse or schema locks and
  document why. Prove failure/retry behaviour with applicable durable-job tests.

2026-12-13 completion. [Explicit profile commands](profile_command_contracts.md)
authorize and retain the actor, profile, calendar, plan, sources and recipients.
CLI, HTTP, console, scheduled and Telegram attempts share execution and retry
checks. Per-profile barriers allow independent work and retain shared source,
warehouse, deployment and schema protection. Unknown Telegram outcomes require
review. Revision `20260910_explicit_profile_commands` retains the previous 38
revisions. See [local evidence and limits](refactor_handoffs/16.md). Step 17a
can proceed separately. No provider activation, deployment, coordinator wiring
or prescription propagation occurred.

### 17a: Versioned coaching context

Scope: evolve the existing immutable seam into a versioned snapshot consumed
through clear application/domain contracts. Avoid an unnecessary wholesale rewrite.

Acceptance:

- Identity, observation cutoff/time zone, ownership/source provenance, freshness,
  availability/capability and confidence have explicit semantics and tests.
- Snapshot construction uses authorized evidence and coherent time windows. It
  distinguishes unavailable inputs from measured zero and discloses compatibility.
- Versioned serialization and diagnostics support reproducible interpretation;
  diagnostic metadata cannot become a second ownership authority.
- Existing generation routes have an explicit migration adapter or use the new
  contract directly. No second competing context-discovery policy is introduced.
- Record which broader architecture concepts remain deferred; a snapshot alone
  does not implement Goal Portfolio, Athlete Model/State, a general Session
  aggregate, or complete prescription/outcome linkage.

Start with both plan-generation context modules, `application/services.py`,
`domain/unified_load_coordinator.py`, and production composition.

2026-12-13 completion. [Snapshot v1](plan_generation_context.md) centralizes
selection, calendar windows, per-source status, confidence, freshness, loaded
generation capability and compatibility. Both loaded routes consume it through
PlanService. A canonical sensitive document and a separate diagnostic digest
identify inputs without assigning ownership. Only diagnostics enter plan
metadata. No new schema or coordinator behavior. See [local proof and limits](refactor_handoffs/17a.md).

### 17b: Prescription propagation and coordinator evidence wiring

Scope: make coordinator decisions reach real workouts and supply its existing
production execution path with authoritative context.

Acceptance:

- Turn the baseline candidate/workout mismatch into meaningful regression coverage.
  Actual persisted/exported prescriptions reflect supported set/intensity changes;
  traces never claim prescription changes that only altered internal scores.
- Verify run and strength candidate conversion, session counting, observation
  cutoffs, phase handling and required-session preservation using real factory
  output, not only coordinator dictionaries. Explain retained approximations.
- The production composition path receives the snapshot; no undocumented fallback
  readiness/load values masquerade as measured evidence.
- Cover sparse/stale inputs and two-profile inputs end to end through generation,
  persistence and export contracts. Make rollout/rollback behaviour explicit.

This is a behavioural change as well as wiring. Do not assume the existing
`test_unified_planner_e2e.py` fixtures prove production prescription semantics.

2026-12-13 completion. [Weekly coordination](unified_global_planner.md)
projects the retained snapshot and leased strength window once per block.
Required lift sessions survive. Finalized assistance sets and structured run
intensity reach persisted baselines, exact-date previews and Wger output.
[17b proof and limits](refactor_handoffs/17b.md) cover synthetic provider
readback and overlapping command owners. The legacy SQL preview functions
remain installed. No new account, migration or production rollout.

### 18: Retire compatibility decision paths

Scope: remove obsolete unrestricted decision adapters and mixed aggregate
dependencies after replacement consumers and migration policy are proven.

Acceptance:

- Maintain a consumer inventory: remove, replace, or explicitly retain each legacy
  adapter, null-owned lane, summary/view, old cycle table and refresh operation.
  Shared catalogue and legitimate operator analytics need not become personal data.
- Verify all supported multi-profile coaching entry points cannot consume another
  athlete's personal evidence. Any retained exception prevents an unqualified
  isolation-complete claim and must be named with its scope.
- Prove upgrade from retained historical data and document the migration window,
  supported rollback and preservation/export policy before destructive retirement.
- Distinguish locally verified completion from production migration/deployment.
  Record remaining Wger product-correctness and broader architecture work explicitly.

2026-12-13 completion. [18](refactor_handoffs/18.md) retires mixed decision
readers and default inheritance. Exact owned history, goals, plans and traces
apply across supported routes. Retained settings-only history, privileged
maintenance and warehouse analytics remain separate. The [inventory](compatibility_retirement.md)
records exceptions, preservation, export and rollback. Revision 39 stays intact.
No destructive retirement or production verification. Proceed to W03.

## Wger correctness deliverables

The detailed product requirements remain in
[wger_prescription_correctness_roadmap.md](wger_prescription_correctness_roadmap.md).
This plan owns their IDs, integration order and handoffs.

W01 established the [payload/outcome evidence baseline](wger_payload_outcome_contracts.md):
API v2 with the checked-in 2.5.0 schema and pinned upstream 2.5 source. The actual
deployed release and computed provider behavior remain unverified. Integer
resource IDs are installation/table scoped; exercise UUIDs support cross-server
catalog identity. Name/date routine matching is not ownership (public routines
may be returned). 14 now scopes empty/all-skipped imports and persists omission/window provenance;
empty repetition evidence never proves zero activity. 13b now
replaces the characterized stale equal-payload export mappings with durable
connection-owned intent/pointer state and exact-ID verification. W02 has completed UUID catalog
metadata and canonical target validation with explicit unknown defaults and
transient per-row omission reasons; see [performance contracts](exercise_performance_contracts.md).
Legacy plans/provider output remain repetition-shaped. No known-kind production
rules or historical duration/side evidence were inferred. 13a/13b/14 retain connection, export and evidence
ownership work and the second-account gate. 17b now coordinates effective prescriptions within existing repetition semantics.

| ID | Scope and acceptance |
| --- | --- |
| W01 | Characterize exercise, set, logging, unit, rest and routine contracts against the supported Wger API/version. Identify remote-ID boundaries, import omissions and export mismatches. Use fixtures/contract tests; distinguish documented, locally tested and live-verified behaviour. Establish evidence for 13a/14, without changing provider output. |
| W02 | Define explicit performance kind, canonical units, laterality and rep interpretation, linked by stable exercise identity rather than display name. Add validation and compatibility behaviour without changing provider output. Document how unsupported outcomes are represented so 14/15 do not mistake them for zero work. |
| W03 | Add profile-owned inventory for bars, plate quantities/symmetry, fixed or adjustable dumbbells and machine increments. Deterministically normalize or reject achievable loads with a documented rounding/tie policy. Retain calculated and prescribed targets for audit; prove the roadmap's impossible-load example and non-barbell cases. |
| W04 | Implement supported laterality, repetition, duration, body-weight and weighted-hold semantics across persistence, local output, import, export and derived facts. Test left/right logging without double-counting, 30/60-second holds, and zero-external-load exercise. Revisit 14/15 contracts when introducing new outcome kinds. |
| W05 | Add profile rest policies with exercise override > profile group > application default precedence. Distinguish warm-up, main lift, assistance and core. The same effective rest must appear in preview, persistence and export. |
| W06 | Complete integrated PostgreSQL and Wger contract scenarios across ownership, semantics, achievable loads, rest and partial-failure retries. Inventory coverage delivered earlier, fill remaining gaps, and identify any unverified live-provider behaviour precisely. Do not replace earlier per-stage tests with this final gate. |

2026-12-13 completion. [W03](refactor_handoffs/W03.md) adds
[profile equipment](profile_equipment.md), revision 40 and audited achievable
loads for owned generation, calibration and export. Prepare inventory explicitly
before use. [W04](refactor_handoffs/W04.md) adds revision 41 and reviewed UUID
targets, timed evidence and separate side slots. Rules and generation inputs
require explicit configuration. No live provider or rollout proof.

2026-12-13 completion. [W05](refactor_handoffs/W05.md) adds revision 42
and [profile rest](profile_rest.md). Owned plans freeze seconds at generation.
Warm-ups have a separate default. Earlier rows retain historical export rules.

2026-12-13 completion. [W06](refactor_handoffs/W06.md) verifies adjusted
replacement and import across failed readback, changed authority, inventory
and rest, lost cleanup responses and retained command retries. The
[coverage inventory](testing.md#w06-integrated-coverage) distinguishes raw
synthetic responses from live behavior. No runtime or migration change.
A separate decision on isolated provider verification is proposed only.

## Deferred scope and definition of completion

Core ownership completion means supported coaching workflows select, derive,
persist and deliver personal data under the correct authority. Wger product
correctness completion additionally requires W03-W06. Neither milestone alone
means the entire final coaching architecture has been implemented.

The Goal Portfolio, broader Athlete Model/State, generalized session and
prescription/outcome aggregates, and replacing calendar-only lifecycle progression
need their own scoped decisions if required. Preserve them as explicit backlog
items instead of assuming 17a implements them implicitly.

## Plan changes

| Date | Change | Reason |
| --- | --- | --- |
| 2026-09-06 | Established the working register, delivery protocol and initial Stage 12 prompt. | Persist the reviewed sequence and make each chat's results inform the next. |
| 2026-09-06 | Place W01/W02 before connection/evidence implementation; include ambiguous previously-derived strength evidence in 14. | Provider semantics and existing provenance affect safe ownership migration. |
| 2026-09-06 | Deliverable 12 uses explicit global-command authority for unscoped API/browser workflows; restricts global diagnostic reports and removes public global strength joins. | Assignment or operator role cannot authorize a default that a job resolves later; 16 retains durable target propagation. No new job system or persistence change. |
| 2026-09-06 | Record initial authority/legacy/source contracts and owner IDs for residuals; retain 17b prescription propagation and W01 next. | Close immediate exposure without changing coaching algorithms, guessing evidence ownership or enabling another Wger account. |
| 2026-09-06 | Complete W01 with synthetic payload/outcome contracts, pinned 2.5 provider source and explicit live-verification limits; W02 next. | Establish metadata/identity prerequisites, import losses, public routine lookup and export-state risks without changing runtime behavior or delivery order. |
| 2026-09-07 | Complete W02 with UUID-keyed catalog metadata, canonical target validation, unknown-only seeding and transient omission coverage; 13a next. | Existing integer-ID/name seeds cannot prove performance rules. Preserve legacy plan/provider output; W04 owns adoption, 14/15 own durable omission/evidence propagation. Disposable PostgreSQL verified retained data and repeatable seeding. No scope/order or activation-gate change. |
| 2026-09-07 | Complete 13a with immutable provider/profile identity, explicit configured-source binding, protected rotating credentials and source checkpoints; 13b next. | No historical attribution or default-following ingest. One lifetime connection per provider/profile; immutable Wger legacy execution slot; additional Wger execution remains disabled. Wger account discovery is operator-attested because the checked-in user-profile schema lacks immutable account identity. Remote export/evidence/derived ownership remain in 13b/14/15. |
| 2026-09-07 | Complete 13b with owner-selected export, durable source/intent/request/object state, UUID readback, verified promotion and owned cleanup; 14 next. | Null plans are export-ineligible and old export rows remain historical. No name-based authority or unsafe POST retry; unknown root outcomes require provenance review. Equal-payload replacements update pointers. Disposable PG and synthetic provider contracts cover failures/lifecycle/isolation. Additional-account execution remains disabled; evidence/derived ownership and 17b stay deferred. |
| 2026-09-08 | Complete 14 with separate source-owned raw/revision/current/window evidence, immutable session/log keys, UUID checks and leased assessment/calibration; 15 next. | Pre-14 owned results/TMs have no provable input source and are retained/quarantined, with unverified owned values excluded. Null-TM eligibility stays in 15. Legacy derived views do not include new owned imports; additional-account execution/public strength stay gated. Disposable PostgreSQL proves retention, overlap, retries, failure and lifecycle isolation; provider transport remains synthetic. |
| 2026-09-09 | Keep 15 in progress after implementing scoped derived facts, revision-verified owned TMs and consumer fallback closures. | Null TMs are ineligible for every persisted profile; retained history is unchanged. Workload/calibration use seven-day fetch freshness; historical assessment eligibility follows exact input revisions. Personal unlocks remain unavailable at the initial cap because completion linkage is unproven. This does not satisfy the unlock criterion or authorize 16, another Wger account, or coordinator wiring. |
| 2026-09-10 | Complete 15 with explicit operator-reported prescription completion and scoped difficulty grants; 16 next. | Existing Wger evidence cannot prove completed prescriptions. After the recommended reporting workflow was surfaced, the user requested continuation. Exact owned reports replace date/exercise completion inference while preserving numerical thresholds, all historical records and existing episode prescriptions. Disposable PG proves scoped state, corrections, leases, constraints and failure/retry behavior. Unsupported repair now rejects before sync; default-profile lookup failures cannot select legacy TMs. No onboarding bootstrap, owned repair replacement, account activation or later-stage implementation. |
| 2026-12-13 | Complete 16 with retained profile commands, recipient delivery and scoped worker locks. | Replace temporary global execution restrictions only for authorized targets. Keep shared resource locks, exact evidence and provider gates. Review uncertain sends manually. Step 17a is next. |
| 2026-12-13 | Complete 17a with versioned coaching inputs. | Retained command calendars bound both histories. Correct timestamp filtering to local midnight. Preserve current verified maxima and loaded gates. 17b remains next. |
| 2026-12-13 | Complete 17b. Proceed to 18. | Bind budgets to snapshot v1, project real prescriptions and prevent previews mixing weeks. Keep every historical record and provider gate. |
| 2026-12-13 | Publish and verify each delivery branch for fresh chats. | The 17a baseline was absent from the initial checkout. Pin the tested commit and verify the handoff before starting the next step. |
| 2026-12-13 | Complete 18 locally. W03 next. | Exact owner selection replaces default inheritance. Retain historical objects for rollback and operator analytics. No schema change. |
| 2026-12-13 | Complete W03 locally. W04 next. | Preserve generation inputs and effective loads. Require explicit inventory and block incompatible replay. No changes to side, time, rest or completion rules. |
| 2026-12-13 | Complete W04 locally. W05 next. | Preserve legacy reps and scope new seconds and side entries to reviewed UUIDs. Timed facts remain separate from external volume. |
| 2026-12-13 | Complete W05 locally. W06 next. | Freeze profile and UUID/group rest once per prescription. Keep settings changes out of existing plans and frozen retries. |
| 2026-12-13 | Complete W06 locally. Close the register. | Retain earlier suites and exercise the publication boundary in both directions. Live behavior remains unverified. |

## Related references

- [Profile jobs and delivery](profile_command_contracts.md)

- [Multi-profile migration behaviour](multi_profile_migration_note.md)
- [Current plan-generation context](plan_generation_context.md)
- [Strength programme episodes](strength_programme_episodes.md)
- [Unified planner](unified_global_planner.md)
- [Readiness adjustments](readiness_adjustments.md)
- [Exercise performance contracts](exercise_performance_contracts.md)
- [Provider connection contracts](provider_connection_contracts.md)
- [Wger export contracts](wger_export_contracts.md)
- [Wger evidence contracts](wger_evidence_contracts.md)
- [Scoped strength facts and TM policy](scoped_strength_facts.md)
- [Reported strength completion and scoped difficulty](strength_completion_contracts.md)
- [Testing](testing.md) and [schema management](schema_management.md)
