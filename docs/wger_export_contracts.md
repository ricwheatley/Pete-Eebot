> Historical design record. For current strength sources and operations, see [JEFIT operations](jefit_read_operator.md).

# Connection-owned Wger export and replacement (13b)

[W06](refactor_handoffs/W06.md) exercises a retained replacement after
failed verification. Recheck live authority and equipment before resuming
staging. If publication succeeded and the old routine deletion response was
lost, verify the promoted resources and reconcile the exact old ID before
closing cleanup. A synthetic 404 proves only the local recovery path.

[W05 rest](profile_rest.md) projects frozen integer seconds to each entry.
Verify the rest resource and its integer value before promotion. Replacements
use stored intervals. An edited policy cannot change a retained intent.

[W04 projection](exercise_performance_contracts.md#api-v2-and-pinned-wger-25)
adds explicit units and rounding, physical side entries and timed amounts
before freezing. Changed unit bindings block retry. Existing intents without
reviewed snapshots use the old request shape. Labels remain presentation only.

15 now supplies [explicit reported completion and scoped difficulty](strength_completion_contracts.md).
Operator reports establish exact owned prescription completion; Wger observations
remain separate performance evidence. No provider/export mapping supplies completion
authority, no historical row is attributed, and all existing rollout gates remain.

[15's scoped strength contract](scoped_strength_facts.md) supersedes the
remaining global-derived/TM and unconditional public-strength withholding notes
below. Export intents, journals, UUID checks, exact-ID recovery and the secondary
execution gate are unchanged. Owned legacy target repair now fails before
unscoped TM reads; valid managed prescriptions remain the supported export input.

The [delivery plan](refactor_delivery_plan.md) owns order and rollout gates.
This contract supersedes W01/13a's export-state and null-plan compatibility gaps.
[Provider identity and credentials](provider_connection_contracts.md),
[authority restrictions](profile_authority_contracts.md),
[API v2 / 2.5 baseline](wger_payload_outcome_contracts.md) and
[W02 performance semantics](exercise_performance_contracts.md) remain applicable.

## Equipment gate

[W03](profile_equipment.md) checks achievable loads before readiness, new
submission and unpublished resume. It preserves the frozen payload and the
existing ownership, recovery and cleanup rules. The old W01 wire example
with 33 kg does not establish operational eligibility.

## Selection and explicit historical transition

`WgerExportService` loads `training_plans.profile_id` before selecting a client,
examining export state, assessing readiness or making provider calls. Default
composition constructs the client for that persisted owner. An explicitly
injected client must match that owner; failure never tries another client.
The connection lease checks persisted activity/disconnection and the immutable
legacy execution slot. A plan row lock prevents ownership changing during work.
The durable intent's composite plan/profile FK then prevents reparenting/deleting
a plan with export provenance. No metadata, requester ID or profile default is
an export owner.

**Null-owned plans are export-ineligible**, including dry-run, forced export and
stored-week replacement. They remain readable under the existing plan contracts.
The supported transition is to create/select a new persisted profile-owned plan
through the existing plan lifecycle and explicitly bind the configured Wger
source to that profile using 13a's command. Neither binding nor this migration
adopts the old plan or its export history. No null-plan copy/adoption command is
introduced. Reviewing and assigning historical provenance is separate work.

The old `wger_export_log` is retained unchanged as ambiguous history. Its
unscoped `was_week_exported` / `record_wger_export` DAL and abstract ports are
retired. Existing rows, even when their plan is owned, cannot authorize skipping,
reusing or deleting a routine. First export under the new ledger creates a new
routine; unmapped historical and public routines are left alone. An operator
must review those objects separately if they want them removed. A new source
binding, matching date/name or current default cannot supply the missing history.

Only the immutable legacy Wger slot can execute. Registration of other profiles'
connections does not activate them, including after disconnect, deactivation,
default changes or credential rotation. No environment switch bypasses the gate.
13a/13b/14 selection, reconciliation and consumer gates must pass before any
additional-account activation; 15 still owns remaining decision isolation.

## Durable identities and state

Revision `20260907_wger_connection_exports` is additive and uses the
[authoritative runner](schema_management.md). It creates empty tables:

| Table | Authority and retention |
| --- | --- |
| `wger_export_installations` | One installation UUID/canonical URL pair, immutable and retained. |
| `wger_export_sources` | Exact immutable Wger connection/profile/installation/URL/account identity, with a composite FK to 13a's registry. |
| `wger_export_intents` | UUID, connection, authoritative plan/profile, week number/start, request key, payload hash, immutable payload and exercise UUID snapshot, previous owned intent, phase. |
| `wger_export_operations` | Per-intent operation key, method, resource path and exact JSON request, committed as `pending` before sending; acknowledged response becomes immutable `done`. No credentials or auth headers. |
| `wger_export_objects` | Only acknowledged POST IDs. PK is installation/resource table/ID; connection and originating intent/operation remain attached. Another account cannot claim the same installation/table/ID. Retired mappings cannot be revived. |
| `wger_export_weeks` | Current connection/week pointer. Composite FKs require the selected routine to belong to that very intent and connection/week. Pointer and publication phase commit together. |

Integer resource IDs are installation/table scoped. Identical IDs on different
installations or in different resource tables remain distinct. Account authority
is additional to that uniqueness boundary. Numeric exercise references freeze
the local catalog UUID in each intent and must match `/exercise/{id}/` on the
selected server before any create. A mismatch fails; there is no numeric-ID
portability, name lookup or automatic cross-server remap. Retries use the frozen
UUID even if the local catalog changes. UUIDs do not grant account authority.

Source, intent, operation and object provenance cannot be deleted through normal
DML. Identity/payload/request fields are immutable, operation acknowledgments
cannot be rewritten, and intent phases move forward. Active publication checks
the expected predecessor; equal payloads never suppress a new pointer update.
One unfinished intent per connection/week prevents competing replacements.
Other connections/weeks retain their own keys and state.

The whole operation holds 13a's same-source lease plus a plan row lock. Journal
transactions commit separately while these leases remain held. A provider failure
must not roll back the pre-send record. This requires pool capacity for the source
lease, plan lease and short journal/readiness transaction (at least three free
connections for one export; size for other concurrent work). Shared resource
locks are listed in [16](profile_command_contracts.md).

## Export, replacement and retry behavior

Normal export retains prescription validation/readiness semantics. Stored-week
replacement uses stored effective rows, rejects an empty stored week and never
assesses readiness or writes the plan. Sender, generation, orchestrator/rollover
and web replacement all reach this same service; sender no longer performs
readiness before the service has checked ownership. API and browser jobs recheck the retained actor, profile and initial active plan. No new public connection endpoint exists.

An unfinished intent resumes its frozen payload before readiness or payload
reconstruction. A different plan, week or explicit request key cannot replace
unfinished work. Normal completed-export skipping requires the current scoped
mapping and provider readback, never the old log. Force mode still reassesses
idempotently. If the desired payload/catalog snapshot equals the current verified
state, it reuses that acknowledged result. Missing/changed mapped resources lead
to a new staged replacement, with a fresh mapping even for equal payloads.

Trusted application methods also accept `request_key` for deliberately requesting
a fresh equal-payload replacement. Keep that key across retries. It is unique
within the immutable connection, so two profiles can use the same string safely.
An existing key returns/resumes its recorded intent without readiness. Reusing it
for another target is rejected; a completed superseded/changed intent cannot be
republished. Calls without a key recover pending work and deduplicate verified
identical completed state. Step 16 derives a stable key from the retained command UUID, plan ID
and week. A replacement cannot follow a newly active same-date plan.

The state sequence is:

1. Commit the immutable intent and each operation before issuing its request.
   Build a new staging routine and its days/slots/entries/configs. Never list
   routines or reuse a name/date match. Names are presentation only.
2. Verify local expected day/entry counts and read every acknowledged create by
   its exact resource endpoint/ID. Compare submitted fields, hierarchy relations
   and numeric values. Missing IDs, malformed responses, missing resources or
   changed fields fail verification. No old routine is deleted at this point.
3. Mark `verified`, PATCH the known staging routine to its canonical label, then
   read back the promoted tree. Commit the current pointer and `published` phase
   together. Both old and new routines may exist during this interval.
4. Delete only the recorded predecessor routine under the same connection/week.
   Read back absence before recording retirement and `complete`. If cleanup
   fails, the new pointer remains published and retry continues cleanup. Published
   retries verify the new tree still exists before deleting the predecessor.

Readback checks raw submitted resources. It does **not** certify computed workout
dates, rounding, UI behavior, units inherited from account defaults, absence of
unrequested remote extras or provider execution. See the newer equipment, performance and rest
contracts above for changes since 13b.

Optional custom stretch exercise creation uses the same journal. It no longer
finds/patches translations by display name during export. A new intent creates
its own catalog resources and retains their exact IDs; acknowledged operations
replay locally. Those catalog objects are retained when routines are retired,
because routine deletion does not establish authority to purge shared catalog
usage. Deliberate new replacements can therefore leave additional catalog
entries. Catalog reuse/retirement needs a separate reviewed policy, not names.

## Failures and operator recovery

POST/PATCH/DELETE transport calls have **one attempt**. Only safe reads retain
network retries. A bound client refuses mutations outside an export journal.
Prepared requests survive worker/provider/database failures. Successful POST
responses and object mappings commit atomically; a failed acknowledgement leaves
the operation pending and confers no object authority. A duplicate returned ID
cannot silently overwrite another mapping.

| Failure | Safe next action |
| --- | --- |
| Intent or pre-send transaction fails before committing | No provider write was authorized. Retry loads durable state first. |
| Pre-send commit response is lost | Conservatively pending; the worker cannot prove whether a create was sent. Never repeat the POST. |
| POST response or acknowledgement is lost | Pending means unknown, not failure/absence. A retry cannot infer the resource from names or blindly repeat the create. |
| Known staging child create is pending, or verification fails | Resume known acknowledgments/readback where possible, or explicitly abort the acknowledged unpublished staging tree and start a new intent. |
| Routine or custom catalog create is pending without acknowledged ID | Requires external operator provenance review. Automated adoption, deletion, force-reset and “assume not sent” recovery are unsupported. That connection/week remains blocked. |
| Promotion response/acknowledgment is lost | GET the recorded staging ID; accept the desired fields if already applied, otherwise repeat the same idempotent PATCH after ownership checks. Keep the old routine. |
| Publication commit response is lost | Read the durable phase/pointer. Reuse the same intent/routine; do not create another one. |
| Cleanup DELETE response/acknowledgment is lost | GET the owned predecessor ID; confirmed 404 completes cleanup, otherwise retry that exact owned deletion. |
| Credential failure, disconnect, inactivity, server/UUID mismatch | Stop. Never switch credentials, owner, account or server. Same-identity reconnect/rotation retains all state. |

The trusted local CLI exposes exact-identity recovery:

```bash
pete connections wger-export-status CONNECTION_UUID INTENT_UUID
pete connections wger-export-retry CONNECTION_UUID INTENT_UUID
pete connections wger-export-abort CONNECTION_UUID INTENT_UUID
```

Status reads retained identity/phase/operation keys without contacting Wger and
works while disconnected. Retry loads the recorded target and still obeys
activity, credentials and legacy-slot gates. Abort deletes only an acknowledged
unpublished staging routine, confirms absence, retains provenance and marks the
intent aborted; it never deletes the current published routine or unknown root.
Abort can itself be retried after cleanup/ledger failures. Unknown root/catalog
outcomes intentionally have no automatic resolution command. Inspect provider
audit/provenance externally and design a reviewed recovery if one occurs; merely
supplying a visible numeric ID would not prove ownership.

## Rollout and remaining boundaries

No live account was contacted or mutated during 13b verification. Synthetic HTTP
contracts plus disposable PostgreSQL do not verify deployed Wger behavior or
operator account attestation. Numeric account ID, installation UUID and canonical
URL remain operator-attested under 13a. Credentials can rotate within that exact
identity; restoration/replacement of a provider database still requires review.

Upgrade with the authoritative runner. Old history is retained and new tables
start empty; no ownership backfill occurs. Earlier binaries may reject the new
ledger or restore unsafe export behavior, so a binary rollback must respect
schema/version gates and the backup/restore policy. Do not drop the export ledger
or reset an existing database to recover remote uncertainty. No downgrade,
production migration, push or deployment was performed.

[14 implements scoped evidence](wger_evidence_contracts.md), durable omissions/
coverage and managed assessment provenance, and quarantines ambiguous historical
owned results/TMs. Export mappings never attribute historical workout evidence.
15 owns derived facts and TM eligibility. Public strength remains explicitly
unavailable; a transient diagnostic or empty repetition window is not proof of
zero activity. Additional-account execution remains disabled. 16 supplies durable job targets, keys and delivery. [17b](unified_global_planner.md) exports projected assistance sets and steady-run
instructions from stored rows. Only finalized changes supply generation notes. See [13b's handoff](refactor_handoffs/13b.md)
for exact test results and remaining verification limits.

## J06 switch and rollback

Keep all Wger journal rows and source reservations. A fenced profile cannot
export, replace, abort a staged export or retry an old command. Resolve
uncertain effects before rehearsal. Rollback leaves execution disabled.
See [source fence recovery](durable_operation_recovery.md#j06-source-fence).
