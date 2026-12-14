> Historical design record. For current strength sources and operations, see [JEFIT operations](jefit_read_operator.md).

# JEFIT delivery plan

Created 2026-12-13 on main `42fd6778321d32b4d287a268fc283e9134a57b8f`.
[Current prompt](jefit_handoffs/next_prompt.md) · [Handoffs](jefit_handoffs/README.md) · [API guide](jefit-mcp.md)

**J06L closed. J06C shadow read matched and stopped per operator.**
[J06D](jefit_handoffs/J06D.md) adds an opt-in daily reader offline.
Next is a release review for revision 49. No recurring access or switch
is authorized. The [trial record](jefit_handoffs/J06L.md#operator-closeout--2026-12-14)
is operator evidence. Preserve the isolated ledger and do not repeat the run.
Production activation and Wger cutover each require separate authorization.
J07 remains blocked. See [REST v1.1](jefit_rest_contract_v1.md#j06v-extension-v11)
for operator observations superseding the original evidence baseline.

[J01 v1](jefit_rest_contract_v1.md) closes offline
characterization. J02 proves offline identity and isolation only.
[J03 storage](jefit_evidence_contracts.md) retains synthetic observations only.
Audit pointers cannot supply completed history or authorize reconciliation.
[J04](jefit_handoffs/J04.md) tests import and replay offline. No real JEFIT
observation is eligible for completed history or coaching context.
[J05](jefit_handoffs/J05.md) reports this explicitly in scoped history
and v2 context. [J06](jefit_handoffs/J06.md) completes disposable
rehearsal including populated recovery on delivery/J06-continuation.
No cutover or reviewed rollback window exists.
Do not begin retirement.
Keep unverified connections inactive and sync off. Account
identity, finality, window coverage and enabled units still require verification. The
[refactor](refactor_delivery_plan.md) remains closed at [W06](refactor_handoffs/W06.md).
Its disposable Wger compatibility experiment is out of scope.

JEFIT owns strength programming, equipment selection, progression, rest and
execution. Pete reads completed workouts and keeps a profile-owned record.
Existing reports and recovery context may use observed activity. Pete must
never prescribe or adjust JEFIT workouts, write history upstream, or treat
a JEFIT session as proof of completing a historical Pete prescription.
Preserve running, nutrition, body composition, health and their delivery paths.

## Delivery register

| ID | Deliverable | Requires | Status | Record |
| --- | --- | --- | --- | --- |
| J01 | Characterize completed workout reads | Guide and W06 baseline | complete | [J01](jefit_handoffs/J01.md) |
| J02 | Bind a read-only JEFIT connection | J01 | complete | [J02](jefit_handoffs/J02.md) |
| J03 | Store workout evidence and revisions | J02 | complete | [J03](jefit_handoffs/J03.md) |
| J04 | Import, backfill and reconcile | J03 | complete | [J04](jefit_handoffs/J04.md) |
| J05 | Read history and supply observed context | J04 | complete | [J05](jefit_handoffs/J05.md) |
| J06 | Prepare and verify the source switch | J05 | complete offline including recovery | [J06](jefit_handoffs/J06.md) |
| J06V | Implement operator verification follow-up | J06 and independent review | complete offline | [J06V](jefit_handoffs/J06V.md) |
| J06T | Prepare isolated trial controls | J06V and preparation decision | complete offline | [J06T](jefit_handoffs/J06T.md) |
| J06L | Isolated operator trial runner | J06T and conditional operator authorization | complete, operator agreed | [J06L](jefit_handoffs/J06L.md) |
| J06A | Prepare production reads and approved history | J06L agreed and operator authority for engineering | complete offline | [J06A](jefit_handoffs/J06A.md) |
| J06B | Production read and review controls | J06A review and engineering authority | complete offline | [J06B](jefit_handoffs/J06B.md) |
| J06C | Shadow-read deadline and recovery hardening | J06B assessment and engineering authorization | complete offline | [J06C](jefit_handoffs/J06C.md) |
| J06D | Daily saved activity and corrections | J06C shadow comparison and engineering authority | complete offline | [J06D](jefit_handoffs/J06D.md) |
| J07 | Retire obsolete paths and verify regressions | J06, verified cutover and reviewed rollback window | blocked | — |

## Delivery protocol

Follow the [refactor protocol](refactor_delivery_plan.md#delivery-protocol)
with this register and the separate `docs/jefit_handoffs/` directory. Leave
W06 and the old opening prompt intact. Each fresh chat covers one requested ID.

### Opening a delivery chat

1. Inspect Git status, HEAD, origin and applicable AGENTS.md. Preserve unrelated
   work. Fetch the named branch. Compare its tip with `git ls-remote --heads origin`,
   verify its sole parent is the full supplied commit, check the diff changes only
   `docs/jefit_handoffs/next_prompt.md` and compare the fetched prompt with the
   supplied text. Stop and report any mismatch.
2. Read this plan, the index, relevant records and actual implementation from
   that tip. Check for subsequent work on main, verify prerequisites, state
   scope and discrepancies. Start a fresh branch from the verified tip, normally
   `delivery/J01` etc. Use a new name if occupied. Never reset unrelated work.
3. Apply the acceptance criteria below. Follow [testing](testing.md) and
   [schema management](schema_management.md). Keep tests offline with synthetic
   data and guarded disposable PostgreSQL. Use new manifest revisions for
   schema changes. Preserve prior checksums and prove clean and retained upgrades.
   Document material scope decisions before proceeding.

### Closing a delivery chat

1. Review the diff, map each criterion to evidence, and report passed, failed
   and unrun checks separately. Update affected contracts, operator guidance,
   this register and next pointer, the index and one dated record per ID.
   Preserve history. Use planned, in_progress, blocked or complete. Split large
   work into stable child IDs with explicit gates if needed.
2. Commit only task-owned work and records. Pin that full commit in a
   self-contained prompt naming repo, branch, verification, prerequisites,
   scope, files, acceptance, tests and closeout. Commit only
   `docs/jefit_handoffs/next_prompt.md` second. If blocked or incomplete,
   hand off the same ID with the exact blocker. Never skip required evidence.
3. Normally push the delivery branch to origin, verify the remote SHA against
   HEAD, recheck parent and prompt-only diff, and report both hashes, limits
   and the complete checked-in prompt. Never force-push. Report publication
   failures without claiming a verified handoff. Stop before the next ID.
   No merge, live provider access, deployment, production migration, scheduler
   change or outbound message is authorized by this protocol.

## Contracts to preserve

- [Profile authority](profile_authority_contracts.md), [connections](provider_connection_contracts.md)
  and [commands](profile_command_contracts.md) govern access. Bind the persisted
  profile, connection, source account, calendar and command target. Recheck
  assignment, activity and credentials under lease. Never fall back to another
  profile, a default account or global credentials on failure.
- Keep the immutable operator-attested Wger execution slot and existing
  [journal](wger_export_contracts.md) protections. Disconnecting cannot free
  the slot. Never replay uncertain creates or infer ownership from names.
  No additional Wger execution. Preserve owned and quarantined history,
  [evidence](wger_evidence_contracts.md), [explicit completion reports](strength_completion_contracts.md)
  and [verified maxima](scoped_strength_facts.md). Both loaded generators
  remain gated while reachable. No bootstrap, repair shortcut or attribution
  of legacy rows.
- Reuse evidence and retry semantics without assigning JEFIT data Wger IDs.
  Store original units and provenance. Keep zero, missing, omitted, stale,
  partial, empty and unavailable distinct. Missing evidence never means zero
  training. No implicit equivalence between exercises, providers or sides.

## Acceptance by delivery

### J01 — Characterize completed workout reads

Produce a versioned contract document, synthetic fixtures and executable
offline contract tests. Inspect the guide, especially sections 1–4, 7 and
9–12. Compare the guide with the existing ingestion and evidence boundaries.
Use direct REST as the target. An MCP tool description or transformed response
cannot establish the raw HTTP contract. No runtime integration or database
change in this delivery.

- Document the minimum GET surface, starting with
  `https://www.jefit.com/api/v2/user/sessions?startDate=…&endDate=…` and nested
  logs and sets. Justify any optional detail or exercise lookup. Distinguish
  session filters from the exclusive exercise-history filters. Record date
  format, inclusivity, timezone, DST, pagination, truncation and caching as
  verified or unresolved. Cover empty, malformed and incomplete collections.
- Map account `user_id`, global and local session IDs, log and set local IDs,
  parent references, `edit_time`, ordering and replacement stability. Preserve
  full `d_` and `u_` exercise IDs. Session lists and log detail can return
  different custom ID forms. Resolve through an authoritative catalog mapping
  or leave unresolved. Never pad, strip prefixes or match by display name.
- Exercise all five logged record types, set types, nullable interval,
  missing versus zero, pounds to kg, mixed and unsupported data. Record
  uncertainties about duration, distance, speed and aggregate units. Include
  corrected, duplicated, moved and disappearing observations.
- Define the minimum evidence for a finished session. The example lacks an
  explicit completion flag. Do not assume elapsed time, a log, a routine or
  a nonempty response proves completion. Unresolved sessions stay out of
  completed history. Cover in-progress and ambiguous cases.
- Model invalid tokens, Elite lapse, forbidden access, throttling and server
  failure. Exercise an omitted log after custom exercise deletion. A smaller
  response alone must never authorize deletion.
- Publish an evidence matrix distinguishing guide statements, synthetic test
  results, directly observed behavior and unknowns. Give a go/no-go for each
  downstream assumption. Supply a minimal separately authorized read-only
  verification procedure with bounded dates, redaction and stopping rules.
  Never commit tokens, real identifiers, private payloads or logs.

J01 can close on a complete offline characterization with documented unknowns.
If a safe design cannot be specified, block the affected work. Require direct
evidence or an explicitly approved conservative policy before relying on any
uncertain behavior. Production activation requires verified identity, completion,
window coverage and units for every enabled metric.

### J02 — Bind a read-only JEFIT connection

Extend `domain/provider_connection.py`, the provider registry constraints,
protected credentials, application connection service and command selection.
Use a read-only personal access token against the fixed HTTPS API origin.
Revise the sample configuration to remove unnecessary JEFIT login fields.
No password login, remote writes or token exposure through redirects or logs.

Prove same-account rotation, active leases, revocation, default changes,
wrong-owner rejection and isolation with overlapping profiles. Pin verified
account identity and reject conflicts. An empty response cannot establish a
new identity. Keep unverified connections inactive. Test refusal of all
non-GET requests and unexpected hosts. Keep live sync off by default.

### J03 — Store workout evidence and revisions

Design profile-owned imports, sessions, exercise logs, individual sets,
exercise references, immutable observations and current pointers. Separate
provider-specific evidence from a shared workout read model. Scope keys by
source, resource type and parent where required. Retain source timestamps,
original fields needed for audit, omissions and coverage under documented
access and retention rules. Keep ambiguous observations separate.

Prove foreign keys reject mixed owners, colliding local IDs remain distinct,
edits retain previous revisions and a failed transaction cannot publish part
of a session. Test both fresh and populated upgrades with Wger history,
journals and receipts unchanged. Document recovery without destructive reset.

### J04 — Import, backfill and reconcile

Wire the bound reader into `domain/daily_sync.py`, composition and retained
command receipts. Support bounded initial backfill and explicit date ranges.
Start with configurable seven-day daily and 30-day weekly overlaps subject
to J01 findings. Do not enable production schedules. Enforce source-local
windows and complete page validation. Respect account limits, wait at least
Retry-After on 429, bound retries and retry 5xx at most once. Stop on access
errors. A lapsed subscription makes coverage unavailable.

Prove idempotence under retries, concurrent imports, moved sessions and edits.
An exact command replay returns its receipt without republishing stale state.
A new observation may supersede an older revision. On partial reads, hidden
logs, cache lag or missing sessions, preserve evidence and flag uncertainty.
Require positive evidence before marking deletion. Test disconnects, time
boundaries and a partial failure without affecting unrelated sources.

### J05 — Read history and supply observed context

Expose a profile-scoped history reader to `application/api_services.py`,
reporting and [versioned context](plan_generation_context.md). Audit
`application/plan_generation_context.py` and `application/orchestrator.py`
for Wger-specific checks. Preserve existing snapshot interpretation and
record source, freshness, cutoff and coverage for new facts.

Prove observed sets count exactly once. Use decimal conversion at
0.45359237 kg per pound. Keep timed work separate from kg × reps, preserve
set types and unknown loads, and never double unilateral work. Avoid counting
Apple Health or Dropbox activity twice. No automatic completion reports,
maxima, calibration, strength targets or new coaching algorithms. Validate
cross-profile denial and honest reporting when workout data is unavailable.

### J06 — Prepare and verify the source switch

Define a per-profile cutover instant and source timezone. Before the boundary
read eligible Wger history, afterwards read eligible JEFIT history. Keep
overlaps separate for review. No destructive migration or fallback on outage.
Rehearse on disposable data with a backup, pending-operation inventory,
drained workers, tested rollback and explicit operator checklist.

Remove mandatory Wger construction and sync from daily jobs, Sunday review,
repair, CLI, API and scheduled command paths for switched profiles. Disable
strength generation, adjustments, exports and replacements there. Retained
commands must never be redirected or replayed across the boundary. Prove a
full cycle without Wger credentials, strength prescriptions or outbound
mutations. Verify running, health, nutrition and reporting still work.
Actual activation is a separate operator decision after verification.
Rollback must preserve new evidence and never resume remote writes implicitly.

### J06V — Verification follow-up before activation

Exercise bounded Unix-second reads and the data-only envelope with protected
synthetic credentials. Retain edits as whole trees. Prove ID replacement,
ambiguity and disappearance handling, reviewed saved-workout eligibility,
exact set conversion and withheld runtime history. Preserve J06 recovery,
all existing commands and the retirement gate. No operational approval,
provider call or activation is part of J06V.

### J06T — Prepare a controlled read-only trial offline

Keep the HTTPS refusal and retained operations intact. Use only synthetic
ports, an independently approved inactive source, immutable trial identity,
two adjacent historical dates and at most three GETs. Exercise denial,
expiry, revocation, quota races, backoff, restart, replay, uncertain sends
and in-memory agreement. Prove clean and retained upgrades and regression
lanes. No production issuance, live provider access or admission to history.
Return for a separate trial decision under the [protocol](jefit_rest_contract_v1.md#j06t-offline-trial-protocol).

### J06L — Isolated operator trial runner

Prepare a standalone Pete-host console for the J06T command. Preserve all
offline gates. Use an isolated installation and trial database, the existing
revision 46 ledger, a private one-use grant, fixed GET transport, absolute
deadlines and independent count comparisons. Verify with synthetic inputs,
mocked HTTPS and disposable PostgreSQL. The [operator steps](jefit_trial_operator.md) are historical. No activation or J07.

### J06A — Production integration readiness

Prove protected version staging, independent binding and token proof,
retained single-request ingestion, shared reservation and stop handling,
immutable correction history and expiring exact-window owner review.
Test positive reporting and withdrawal under the fence on disposable
data. Require independent read and cutover decisions. Keep the issuer,
transport, grants, scheduler and report wiring out of production.
Prepare the activation and rollback checklist. Stop for offline review.

### J06B — Production integration completion

Deliver an independently controlled PAT proof, hidden owner provisioning,
a distinct grant and a single manual capture over approved closed dates.
Enforce cumulative and rolling caps under the account lock. Exercise
inspection, approval, correction, withdrawal and scoped closed-day reporting
on disposable data. Retain trial isolation and Wger barriers. No production
actions. See the [owner runbook](jefit_read_operator.md).

### J06C — Shadow-read hardening

Enforce the absolute production exchange deadline through connection,
transmission and response. Recheck authority after the TLS handshake.
Block account admission after interrupted capture even when a throttle
settled separately. Prove expiry, restart and rotation on synthetic data,
retain the isolated trial rules and complete the deployment checklist.
No live authorization, switch or retirement.

### J06D — Opt-in daily observations

Require separate recurring consent, deterministic closed-date reads under
existing controls, positive-only short saves, replacement of compatible
revisions and withholding on conflicts. Show readable scoped activity in
reports and recovery context after cutover only. Preserve inactive defaults,
manual review, Wger restrictions and rollback. Verify revision 49 offline.

### J07 — Retire obsolete paths and verify regressions

After documented cutover and a reviewed rollback window, inventory remaining
callers and retire unreachable Wger execution and strength programming paths.
Keep historical readers, migrations, provenance, reports, grants and journal
inspection. Review equipment, rest, catalog and shared planning dependencies
before removal. No historical purge or schema destruction under this plan.

Run the applicable full verification lanes, including retained PostgreSQL
upgrade, artifact, isolation, retries, source outages, cutover boundaries and
non-strength functionality. Record residual dependencies, known failures,
operator recovery and actual rollout status. Close the register with a
decision prompt and no implicit next delivery.
