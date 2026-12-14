# J03 and J04 · Offline workout observations

[REST v1 gates](jefit_rest_contract_v1.md) remain closed. No completed
JEFIT workouts can enter Pete. The [repository](../pete_e/infrastructure/jefit_evidence_repository.py)
accepts synthetic observations only by internal convention. There is no production
caller, job, reader, credential input, live transport or schedule.
Do not connect real data. JEFIT controls programming and execution.

## Authority and retention

The offline harness prepares a retained target with an exact inclusive date
pair and enters its scope. The immutable target supplies actor, profile,
calendar and frozen connection selection. The registry supplies the lifetime
account and source zone at the fixed J02 origin. The connection lease locks
the binding and checks activity, connected state, original authority and
assignment, including retries. Reload the protected envelope inside that
transaction. This is local access control only. J02's injected proof cannot
verify live token validity. No fallback, rebinding or default selection.

Restrict the database, dumps and diagnostics to authorized installation
operators. No browser, assistant, report, raw export or cross-profile reads.
Do not grant public access or application DDL, truncate, delete or trigger
control. No runtime grants are required for this offline exercise. Isolate
synthetic test databases. Keep request bodies, tokens, free text, credentials,
headers, exceptions and SQL parameters out of logs and fixtures. The audit
projection selects numeric facts, identifiers, types and units. It discards
unrecognized fields and flags the observation. It is not a sanitizer for
arbitrary inputs. Never supply private payloads. There is no automatic purge,
expiry or cascade on disconnect. Preserve evidence and protected backups
together for the lifetime of the source, including retired identities. Any
real retention period, privacy review or erasure procedure needs separate
approval before activation.

## What a revision means

* One immutable import per target. The source and target foreign keys include
  profile identity. The trigger checks the target operation, connection and
  window. Local recording time and sequence are distinct from provider clocks.
  Coverage describes only the attempt. Partial, empty observation, stale,
  unsupported and unavailable cannot establish complete days or zero activity.
  No checkpoint advances. Import omissions use bounded reason codes.
* A session revision is one ordered JSONB tree, keyed by target and zero-based
  ordinal. Its generated account must match the exact import owner. The
  session key within a source is the pair of global and local IDs. Logs
  belong to that session, sets to that log. The two relational views preserve
  the full path, provider IDs and one-based array positions. Provider index
  remains separate. Positions distinguish conflicts within an observation
  and never establish identity across observations. Each exercise reference
  is a literal source-local list value. Preserve prefixes and leading zeros.
  No detail join, catalog guess, Wger key, side or plan linkage.
* [Audit projection](../pete_e/domain/jefit_evidence.py) retains source
  date and edit fields as supplied, parent references, session counters,
  logged record types, original set type, values, interval and unit labels.
  Parse fractional JSON numbers as Decimal and retain their decimal text.
  Integers remain integers. No conversion or rounding. Weight is guide pounds
  and interval guide seconds only. Preserve absent, null, measured zero and
  empty arrays separately. No inferred units for other metrics.
* Reject invalid source identities before storage. Collapse identical
  duplicates within a collection. Keep conflicting variants, parent mismatch,
  missing collections and unsupported metrics with omission codes on the
  containing revision. Malformed input outside the projection fails closed.
  Never use ambiguous rows as completed facts.
* Under the serial source lease, the target and digest of projected content,
  coverage and omissions identify a retry. A match returns the same withheld
  result without inserts. A mismatch conflicts. New targets append revisions.
  The ordinal range, primary key and deferred count check seal each import
  at commit. A failure also rolls back all children and pointer changes.
* `jefit_current_observations` points to the last locally recorded tree per
  source and session pair without flagged omissions in a partial observation.
  This is an audit index only. Later known stale, empty, failed or flagged
  reads do not displace it. An undetected cached or shorter response could
  still be indexed. Never treat the index as authoritative ordering, complete
  history, freshness, deletion or continuity after a move. Review all revisions
  and attempt states. No provider truth or eligible pointer exists yet.
* The [shared read model](../pete_e/domain/workout_evidence.py) carries
  profile, source, revision, coverage, omissions and completed workouts.
  J03 always supplies an empty completed tuple with explicit verification
  blockers, even for plausible full sessions. No Wger reader changes.
  Future admission requires the full v1 gates and separate reconciliation.

See [recovery](schema_management.md#j03-offline-evidence) and
[verification](testing.md#j03-storage-evidence).

## J04 offline reconciliation

Use the [retained command](profile_command_contracts.md#j04-offline-import)
and [synthetic pages](jefit_rest_contract_v1.md#j04-synthetic-page-protocol).
After local authorization and credential checks, reconstruct an existing
receipt before any request. Otherwise hold the source lock from fetch to
commit. Store failed attempts with sanitized codes and no session trees.
Discard invalid windows including earlier pages. Never erase prior evidence.

Compare validated projections against all retained trees for this profile
and source, including stale revisions. A changed tree, changed session date,
lost log or absent in-window pair marks uncertainty. Neither day of a possible
move has verified coverage. All observed windows also carry possible cache
and hidden-log omissions. Even a matching count cannot rule out silent loss.
No J04 attempt promotes an audit pointer. No checkpoint, day replacement,
ordered winner, tombstone, completed workout or automatic retry job exists.
Deletion would require independent positive evidence for the exact identity
and revision. There is no such verified signal. This full-history comparison
is for bounded synthetic testing. Revisit scale before activation.

## J05 scoped history

[ProfileWorkoutReader](../pete_e/application/profile_workouts.py) takes the
already authorized active profile and inclusive calendar window. The API
resolves the principal first. A retained target must match the profile and
zone. Wger reads continue through the existing leased ports and must match
the expected profile, zone, dates and any retained connection. Daily reports
discard the whole strength projection on a conflicting day or owner and keep
the health rows. Wger exercise groups are still observations only.

The separate `completed_history` in recent workouts and nested coach state
reports source, profile timezone, start and cutoff. It always returns
`unavailable`, reason `verification_required`, unknown coverage and freshness,
and null workout and set counts, kg × reps and seconds for persisted profiles.
Settings have no owned window and return null. The response reveals no JEFIT
account, binding, import state or session. The reader has no JEFIT persistence,
transport or credential dependency. Even a successful offline receipt, a
matching pointer and an empty subsequent read change nothing.

The [domain model](../pete_e/domain/workout_evidence.py) exercises the positive
case only with synthetic proof. The proof represents independent confirmation
of the complete window, owner, source, current revision, exact final session
set, freshness and enabled units. No issuer exists in Pete. A revision here
identifies one immutable selection. A J03 target UUID cannot establish one.
Reject omissions, partial coverage, conflicting repetitions of an identity,
naive instants and out-of-window sessions. Use the full session pair within
the source and the log and set identities within each parent. Collapse
identical repeats. Preserve distinct equal sets and original type and side.
No inference from position, name or timestamps.

Under synthetic verified units only, convert decimal pounds by 0.45359237
and multiply known external kg by observed reps once per untimed set.
Keep measured zero. Unknown load withholds that total. Sum observed seconds
separately, including timed sets with reps. Preserve both measurements there.
No side multiplier, rest, routine default, session total, Apple workout or
Dropbox activity enters either sum. Totals are decimal strings or null.
The [v2 snapshot](plan_generation_context.md#j05-observed-history-v2)
does not route these observations to any coaching or write path.

## J06 source selection

A retained fence is per persisted profile. Its aware instant must map to
a unique midnight in the named source zone because Wger publishes date
buckets. For example, 2026-09-09 23:00 UTC is September 10 midnight in
Europe/London. Wger ends September 9 inclusive. Independently proven
JEFIT sessions start at the instant inclusive. Reject calendar mismatches.
Use local dates for daily projections and UTC instants for comparisons.

The scoped reader clips the Wger request before taking the history lease.
The existing legacy-slot, connection, activity, owner, calendar, coverage
and freshness gates still apply. No post-boundary Wger query on outage.
A crossing report exposes only the eligible Wger prefix and withholds
whole-window load. Excluded Wger rows stay in their source revisions.
The synthetic selector validates the full J05 proof before partitioning
sessions. It returns earlier JEFIT sessions separately for review. Never
deduplicate between providers, add their totals or infer exercise links.
The operational completed window remains unavailable for all actual reads.
No audit view, attempt, account connection or elapsed time grants eligibility.
Rollback retains only the frozen Wger prefix for reporting.

## J06V review

The [v1.1 observations](jefit_rest_contract_v1.md#j06v-extension-v11)
supersede the guide-only baseline. Storage remains synthetic. No schema
change. A command receipt always describes the original attempt. Its
omissions include `data_only_unverified` for the observed wire format.
No receipt or audit pointer is an eligibility grant.

Compare every retained tree within profile, connection and account using
the global/local session pair. Reordering children alone has no effect.
A split identity, move, divergent clock tie, regression, lost log or set,
conflicting exercise or unit, or partially replaced set IDs blocks selection.
Full set-ID replacement with matching indices can be reviewed, as can a
correction retaining IDs. An advancing edit clock is only a hint. Changed
trees retain revision uncertainty until independently checked. Never merge
sets across captures. A later absent in-window pair records missing_session
even for an otherwise valid empty list. Keep all receipts and revisions.
Future deletion reconciliation would need separate explicit confirmation
of exact owner, pair and revision and an append-only decision with provenance.
No deletion mechanism or personal-record input exists here.

**Proposed single-owner policy, inactive.** The owner explicitly saves
finished workouts and may deliberately omit exercises. Require independent
confirmation of those saves for the exact pair set in one immutable capture,
identity and token scope, current trees, fresh complete window, individual
pound interpretation and explicit operator approval. The synthetic
[SaveReview](../pete_e/domain/jefit_review.py) models that record. There is
no production issuer or durable approval store. A successful request,
elapsed time, activity count, lack of active sessions or an import pointer
cannot supply any gate. Recheck the retained command and credential under
lease. Only the latest capture for this source, matching the entire requested
window after the rehearsal boundary, can qualify. Even a later unrelated
attempt conservatively invalidates selection. Empty, stale, structurally
ambiguous and missing-session windows remain withheld.

The explicit rehearsal reader returns J05 history for reporting and v2
context. Runtime reports remain unavailable with unknown freshness and
coverage. Only separate review can certify completeness. Earlier evidence
and omissions stay immutable. For metric-labelled weight_and_reps use exact
Decimal pounds × 0.45359237 × recorded reps once, retaining type and raw
precision. Measured zero counts. Missing external load or reps-only work
prevents a whole-window volume. Unsupported measurements stay in the audit
tree and withhold review. No duration, distance, speed, record, session
aggregate, plan adherence, maximum, calibration, progression or coaching
input is inferred. Never add Apple Health or Dropbox totals.

## J06T restricted trial evidence

The trial never calls the evidence repository. Compare private fields only
in memory under separately approved controls. Discard response bodies and
comparison inputs. Store only a bounded outcome with the retained UUID,
reservation ordinal, connection and coordination timestamps in restricted
PostgreSQL metadata. Protect command targets and backups as sensitive
because dates, source and actor are retained there. No response, PAT,
header, exception, exercise, session ID or workout value belongs in
receipts, logs, public summaries or fixtures. No runtime grants, automatic
expiry or purge. Approve retention and incident handling before real use.

An agreed result says only that three comparisons passed. It never issues
SaveReview, creates a history revision, advances freshness or establishes
zero activity. The J06V saved-workout policy remains proposed and inactive.

## J06L operator decision

The operator confirmed the local single-owner saved-workout policy,
including explicitly saved shortened sessions, independently verified
corrections, preserved prior trees and review of disappearances.
This supersedes the earlier pending policy decision only. Every operational
review, coverage, freshness and unit gate remains. No approval issuer for
completed history, deletion by absence or coaching change. The one-use
trial grant authorizes comparison only. No workout data enters Pete.

## J06A local review policy 1

The closed trial grants no history approval. Operational and offline trees
are reconciled separately. Each operational import retains normalized facts
and omissions. The receipt alone always withholds completion. Only the
latest operational capture for the source can qualify, with exactly matching
dates, profile, connection, current grant and source zone. Even another
window, an empty result or a failed import supersedes earlier eligibility.
An unresolved send or reservation without an import also blocks reporting.

A live owner must independently verify the exact digest and complete set of
saved session ID pairs, identity and scope, current full trees, fresh complete
window and individual weight units. Explicitly saved shortened workouts count
only as performed. Recheck reviewer authority and original command authority.
Approval expires no later than grant expiry or observation plus approved
freshness. Expiry or append-only withdrawal requires a new capture and review.
No automatic approval from timestamps, plan matches or successful comparisons.

Keep prior trees. Review a verified advancing correction as one replacement.
Hold ties, regressions, ambiguous moves, missing sessions or children and
conflicts for investigation. Never infer deletion or combine set generations.
Require supported metric trees and set kinds. Convert independently confirmed
individual pounds to kg once. Keep absent metrics unknown and never substitute
session aggregates. Stale, unsupported, empty or incomplete evidence cannot
prove zero activity. Projection is opt-in for authorized profile readers only.
Normal reports, coaching, prescriptions and messages remain unchanged.

## J06B owner review and report window

The private console displays restricted normalized evidence. Require a
matching digest, full saved pair set and explicit policy 1 confirmations.
Withdrawals append stops. A correction needs a new capture and review.
Do not autoapprove shortened saves, lower missing-session safeguards or
substitute totals. An unresolved reservation or missing import suppresses
previous eligibility even after restart.

PostgresDal supplies only a local reader. For the authorized profile, use
the later of requested start and switch day through the earlier of requested
cutoff and yesterday in the source zone. A retained command cannot advance
past its own previous local day. Only an exact latest reviewed match for
this closed portion can appear, with its own dates. Never label today as
complete. Keep the original requested window unavailable if proof fails.
Other ranges do not inherit approval. Wger history stays strictly before
the boundary. Do not blend sources, change training targets or infer rest.

## J06D local saved activity

A daily policy is independent of SaveReview. Select only the latest timely
post-cutover capture under a still-authorized daily grant for this profile,
connection and source zone. Intersect its returned sessions with the closed
requested range. Never use a shadow capture or carry older observations
forward on failure. Emit SavedActivity with partial status, counts and
exercise references. It carries neither complete evidence nor HistoryProof.

Require coherent owned nonempty trees, distinct identities and indexes,
metric labels, recognized types, positive reps and all required metrics.
Accept a shortened save without comparing to a routine. Under the standing
unit decision convert individual weighted pounds once to kg, rounded only
for display. Reps-only stays unweighted. No inferred total load or recovery
score. Replace a compatible advancing edit as a whole. Withhold on missing
work, conflicting identities, moves, ties, regressions or unsupported data.
An empty response proves no rest day. Expiry, lost proof, stop, unresolved
send, missing import and rollback suppress projection. Preserve audit rows.
