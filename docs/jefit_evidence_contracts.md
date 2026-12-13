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
