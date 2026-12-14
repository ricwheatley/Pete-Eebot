# Durable Operation Recovery

[Step 16](profile_command_contracts.md) applies the same fencing protocol
per `profile:<id>` while preserving exclusive installation work. Job IDs
identify attempts. The immutable command UUID identifies the original
requester, selected profile, calendar, inputs, sources and recipients. Inspect
the job and any pending delivery or provider intent before using
`pete profile-jobs retry UUID`. The retry rechecks the original authority.
Old jobs without a target cannot be converted into profile retries.

## Overview
Pete-Eebot now uses a Postgres-backed lease model for durable operations.

- Jobs enter `queued` then `running`.
- Every claim sets a process-unique `worker_id`, increments `ownership_token`,
  and establishes `last_heartbeat_at` and `lease_expires_at`.
- Callback and subprocess jobs heartbeat for their entire execution. A
  heartbeat atomically renews the job and its matching operation lock.
- Expired leases are marked `abandoned` by a periodic recovery loop, not only
  during initialization.

## Ownership and fencing
- Heartbeat, progress, completion, and failure updates require the current
  `worker_id` and `ownership_token`, an unexpired running lease, and the matching
  lock owner.
- Terminal job state and matching lock deletion commit in one transaction.
- A stale worker cannot renew, complete, fail, or release a lock after takeover.
- If heartbeat fails, ownership is considered lost. Subprocesses are terminated;
  arbitrary callbacks cannot be force-cancelled, but their late job/lock writes
  remain fenced.
- Recovery abandons expired work with `abandon_reason=lease_expired` and prunes
  only an expired or owner-mismatched lock.

## Recovery and shutdown

`ApplicationJobService` starts a periodic recovery thread when the service is
first used. A worker that starts before an old lease expires initially observes
the active lock; a later recovery pass abandons it after expiry.

Shutdown stops new admission and periodic recovery and terminates owned
subprocesses. Callback jobs drain during graceful shutdown where possible. If
the process is forcibly killed, their unrenewed leases expire and another worker
recovers them. CLI jobs close their service only after the synchronous callback
has completed.

Lease/heartbeat/recovery defaults are 300/60/60 seconds. Heartbeat must be less
than half the lease.

## Deployment ownership

The API owns only the short dispatch claim. `peteeebot-deploy@<job-id>.service`
atomically takes it over, increments the fencing token, and runs outside the API
service cgroup. A successful or failed deployment is durable even after the API
restart. A worker/host crash leaves no terminal claim; periodic recovery
abandons it after lease expiry and removes only its matching lock. Retry creates
a new job rather than replaying partially completed deployment steps.

## Operations UI fields
Jobs now expose:
- `worker_id`
- `attempt_number`
- `last_heartbeat_at`
- `lease_expires_at`
- `ownership_token`
- `abandon_reason`
- `progress_summary`

## Troubleshooting
If deploys appear blocked:
1. Open `/console/jobs` and inspect active `running` job heartbeat age.
2. If `lease_expires_at` is in the past, recovery will mark it abandoned.
3. Re-trigger deploy; concurrent requests still return `409 operation_in_progress` while active lease is valid.

## J06 source fence

The [rehearsal checklist](operator_guide.md#j06-offline-rehearsal-checklist)
supersedes retry advice across a switch. Quarantine prior command IDs,
including timed-out children and deterministic scheduler slots. Inspect
receipts and reconcile unknown external effects under the original source
contract. Never replay, relabel or create substitute requests to bypass a
phase conflict. Keep Wger source reservations, export mappings and journals.

A job inventory can be empty while an independent source transaction is
still reading or rotating credentials. The disposable fixture takes the
[connection locks](provider_connection_contracts.md#j06-offline-fence)
before checking pending work on both transitions. On any refusal leave the
phase intact, drain the owner and repeat the complete inventory. Do not
cancel leases or discard pending rows to force progress.

Rollback is an appended stop marker on the isolated J06 database. It
disables further synthetic JEFIT imports and preserves the Wger cutoff,
later observations and all receipts. It does not reconnect or re-enable
Wger. Verify fresh health/report requests independently. If the release
must be reverted, keep workers and network delivery disabled. An older
binary cannot enforce these barriers. Restore the matched backup to a
separate isolated database, preserve the later database intact, and
reconcile every intervening revision and operation before any separately
approved recovery. Never overwrite the only copy of newer evidence.

## J06T trial stop

Close trial admission and revoke the independent grant. Inspect retained
outcomes and reservations privately under the original authority. Preserve
all rows, including pending attempts. An uncertain send or unknown throttle
requires account-wide suspension. No bypass by rotation, restart, fresh
request key or direct SQL. No automatic release exists for an unresolved
reservation or infinite deadline. Require independently verified provider
state and a separately reviewed recovery change. Restore never refunds
quota. Preserve later ledgers and reconcile intervening requests and
deadlines before any further admission. On exposure isolate diagnostics
and follow incident handling, including separately authorized revocation.

No trial changes a source phase. Preserve both J06 drain barriers, pending
operations, Wger reservations, history and rollback markers. Keep workers
and outbound traffic off during isolated restore. No downgrade or replay.

## J06L isolated host recovery

Follow the [stop procedure](jefit_trial_operator.md#stop-and-recover)
and J06T reservation rules. The consumed marker and dedicated PostgreSQL
container, data volume and protected directory are one recovery unit.
A hard alarm or lost SSH connection can leave no receipt. Do not infer
that no request was sent. No production rollback or source change.

## J06A stop and recovery

Keep the closed J06L ledger isolated and unchanged. For a future operational
incident, stop admission, drain commands and disconnect under the source
lease. Disconnect records a permanent grant stop. Revoke affected reviews
and the token independently. Preserve all immutable rows, protected versions,
backoff deadlines and evidence for restricted review. Never refund a slot,
reset a target, or replay a lost response. A 429 persists its full numeric
delay independently. Unknown delays block indefinitely. Investigate any
unsettled attempt or missing import before considering further access.

Use the J06 barriers and pending-work inventory, including uncertain Wger
creates. Restore a matched backup in isolation and compare the post-backup
ledger, grants, stops, targets, reviews, fence and external effects before
any restart. A stale restore cannot authorize a send. If rollback is
separately approved, append the rollback under the exclusive barrier.
Withhold JEFIT history and keep Wger execution and programming fenced.
Never delete a fence, downgrade in place or reactivate an earlier token.

## J06B owner operations

Use the private [status action](jefit_read_operator.md#single-actions)
under owner authority. Freeze on uncertain reads, unaccounted imports,
stale restores, conflicting proof, credential compromise or operator loss.
Preserve target, reservations, deadlines, immutable grant limits, approvals
and withdrawals. Status is diagnostic only. Never manufacture a completion,
erase a slot, or bypass backoff with a fresh credential or request UUID.
Stop under lease and revoke the upstream token and independent proof.
Preserve restricted evidence for investigation. For an interrupted stage
check the disconnected identity and protected version directory privately.
Reconcile post-backup activity before admitting work. Disconnect remains
separate from source rollback. Maintain the J06 drain, uncertain-create
and no-resumption barriers. No in-place downgrade.

## J06C interrupted exchange

1. Treat an alarm exit, lost connection or missing receipt as uncertain.
   Stop admission. Do not restart the capture process automatically. Use
   the private status action from a fresh process and preserve the request
   UUID, reservation, result, import and backoff state.
2. Distinguish a missing result from a settled throttle with a missing
   import. Both block account admission. Zero unresolved sends alone is
   insufficient. A 429 can commit independently before the import rolls
   back. Never shorten the recorded delay or substitute another key.
3. Disconnect under the source lease. Coordinate external readers and
   revoke the PAT and proof independently. Reconcile restricted evidence
   with the incident owner. A stale restore cannot clear the stop. Keep
   the ledger intact across any release rollback. There is no automatic
   repair, override or reset. An unresolved gap requires separately reviewed
   recovery before reopening. Never synthesize a successful import.
4. Preserve Wger restrictions and pending-operation records. This is a
   read incident and cannot authorize a source switch, rollback marker,
   schedule change or retry of an uncertain create.

## J06D timer recovery

Disable the timer on failed or uncertain execution. Use local status and
inspect the retained target, attempt, settlement and import privately.
Never replay a possibly sent request, change the grant to escape backoff,
or reset attempts. A committed same-day result is reused. After a settled
incident and clearance, the next authorized run covers its own overlap.
Longer gaps and out-of-window corrections require separate review. Stopping
withdraws daily eligibility. Preserve all revisions, policies, protected
credentials and stops through restore. Reconcile post-backup sends before
any restart. Rollback freezes both paths and cannot resume Wger automatically.
