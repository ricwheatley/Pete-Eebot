# JEFIT private owner console and daily reads

**Engineering only. No production action is currently authorized.**
These steps describe a future separately approved release on Pete.
Preserve the stopped trial, database and receipt. Never reuse its executable,
grant, files or credential. Do not use the service environment for PATs.

## J06C release checklist

These are independent decisions. Record the operator, approved scope and
expiry privately. No dates, quotas or activation are preapproved.

- [ ] **Deployment.** Pin and verify both delivery commits and the installed
  artifact. Confirm the actual host, service user, profile, Europe/London
  calendar and audit access. Inventory retained commands, pending sends,
  Wger slots and uncertain creates. Resolve conflicts first. Preserve
  normal Wger behaviour, schedules and the closed trial ledger. Obtain
  separate release approval.
- [ ] **Database.** Rehearse a matched, protected backup restore in
  isolation and compare checksums, targets, evidence, reservations and
  stops. Confirm the authoritative runner and probes at revision 48.
  J06C has no migration. Any earlier production schema still needs a
  separately authorized upgrade. No in-place downgrade.
- [ ] **Provisioning.** Confirm approved custody, directory ownership,
  protected backup and retention, private terminal, owner authentication
  and independent fresh proof as described below. Obtain provisioning
  approval. Verify staging is disconnected. Never use a trial secret.
- [ ] **Runtime.** Use only the dedicated single-action Linux process.
  Confirm default unblocked SIGALRM, no competing real-time timer, no
  TLS key logging, tracing or process supervisor that retries failed
  commands. Verify this setup without provider traffic. Never embed the
  capture transport in the web server or a worker.
- [ ] **Shadow admission.** Require explicit read approval for the exact
  generation, closed dates, total cap, shared rolling limit, freshness,
  expiry and incident owner. Coordinate external readers. Check status
  before granting and before each authorized read. Require zero unresolved
  sends and missing imports and no backoff. Record the UUID privately.
  No cutover, history approval or publication follows.
- [ ] **Closeout.** Compare the receipt, counts, dates, ownership and
  normalized facts privately. Confirm no Wger or reporting effects. Stop
  reads at the end of the approved exercise. Keep the ledger and follow
  the separate revocation procedure. Any discrepancy, interrupted console
  or alarm exit requires the [recovery checklist](durable_operation_recovery.md#j06c-interrupted-exchange).

## Deployment and custody prerequisites

1. Review the exact release and dependencies, ledger and revision 48 probes.
   Protect backup, proof and service data separately. Rehearse restoration
   including post-backup operations and retained targets. Obtain deployment
   and production migration authorization independently. Keep scheduler,
   deliveries and Wger unchanged.
2. Use a private Linux terminal without session recording, tracing,
   redirection or shared scrollback. The service account needs exclusive
   ownership of `/var/lib/pete-e/jefit` at 0700 under a trusted parent.
   Keep the database and credential store restricted. The PAT envelope
   contains plaintext protected by filesystem permissions and host storage
   controls. Protect storage and backups accordingly.
3. A separate administrator controls `/etc/pete-e` and
   `/etc/pete-e/jefit-proofs`. Both must be real root-owned directories
   at 0750 with a restricted group granting the service read/traverse only.
   Keep unrelated users out of this group. Install a reviewed, root-owned
   standalone copy of `pete_e/cli/jefit_attest.py` in a trusted location
   outside any mutable checkout. Run only that copy with isolated system
   Python 3.12 (`python3 -I`) and no arguments, after provisioning approval.
4. Independently verify the numeric owner from existing account records,
   current Elite entitlement and exact fresh PAT's read-only selection at
   issuance. Stop if ambiguous. Never enter a write-capable PAT. The
   administrator records a time-limited local attestation. The helper
   names a 0640 file by the token's SHA-256 and returns an opaque version.
   This evidence depends on the administrator's verification. No provider
   introspection or scope inference from HTTP success. Protect even the
   filename. No token is written to the proof file.

## Single actions

Use the reviewed application environment as the service user. The interface
is `python -m pete_e.cli.jefit_operations ACTION` with no other arguments.
The console authenticates an active Pete owner and checks configured MFA
on every invocation. Never share terminal contents. Review displays contain
private normalized workout facts. Store only necessary opaque references in
the restricted operations record.

| Action | Scope |
| --- | --- |
| `stage` | Enter the persisted profile, Europe/London calendar, independent version, owner and PAT. Secret prompts are hidden. Save the returned connection UUID. No read. |
| `authorize-reads` | Requires explicit production read authorization. Confirm profile, connection, version, zone, first and last closed dates, rolling account limit, total request cap, maximum evidence age in seconds and offset-aware expiry no later than proof expiry. Coordinate all competing readers. Confirm the exact decision. This connects the staged source without calling JEFIT or changing Wger. |
| `capture` | Same granting owner and limits. Use an approved subrange. Record the displayed request UUID before confirming one GET. An exact replay of a settled request returns its receipt. Never use a new UUID to bypass a failure. |
| `status` | Inspect account reservation totals, unresolved sends, missing imports and backoff locally, even when disconnected. These counts alone do not authorize a read. |
| `inspect` | Privately review the capture UUID, source, dates, observation time, digest, omissions and readable exercise and set summaries. The manual approval path also displays full normalized trees. No provider access. |
| `approve` | Only after a separate cutover and a fresh eligible capture. Independently compare every tree, unit, edit and saved session with source records. Confirm the digest and enter all saved id/local_id pairs separated by spaces. Certify each policy condition. Give an expiry within both the freshness and grant deadlines. |
| `withdraw` | Permanently withdraw the exact capture review. A new capture and independent approval are required for replacement. |
| `stop` | Disconnect under lease and stop the read grant. Revoke the upstream PAT and withdraw the independent proof separately. Lost ownership or inaccessible console requires administrative containment. |

Manual grants have no automatic repeats, rolling date extension or refresh. Each credential
version supports one immutable grant. For a new grant, disconnect, retire the
old token and proof, then obtain a fresh version and decision. Reconcile
protected orphans before any restart. Preserve the lifetime account binding.
An interrupted send or missing import requires investigation even if a
throttle deadline has passed. See [recovery](durable_operation_recovery.md#j06b-owner-operations).

## Separate Wger decision

There is **no cutover action** in this console. A shadow capture cannot
supply completed work. Before any future switch, follow the [J06 drain and
backup checklist](operator_guide.md#j06-offline-rehearsal-checklist).
Require a distinct authorized switch transaction for the exact profile,
grant and unambiguous local midnight. A shadow-only historical grant cannot
read future dates. Plan a fresh authorization covering closed post-boundary
days and the associated cutover decision. Rehearse any reporting gap.
Rollback remains a freeze. Verify cutover and review the rollback window
before J07. JEFIT owns all programming.

## J06D daily reads

This is a future operating procedure. The prior shadow grant stays closed.

1. Obtain release approval and verify revision 49. Use the custody and Linux
   checks above. Verify the shadow stop, account ledger and external readers.
   Provision a fresh read-only version with independent proof covering the
   intended period. Keep the PAT out of arguments, schedule and environment.
2. Separately agree to ongoing reads and the local saved policy. Confirm
   only explicitly saved work is expected on this account, including short
   sessions, and individual weighted sets represent pounds. If uncertain,
   stay with manual review. Authenticate once through the owner console
   using action `authorize-daily`. Select the staged profile, source, zone,
   inclusive calendar of at most 366 days, shared minute limit, version,
   total cap, maximum age in seconds, overlap and offset-aware expiry.
   Future dates are permitted only in the daily envelope. Allow enough
   time after the last date for the final read. Record the grant UUID.
   The decision connects the source. It makes no request or switch.
3. Only after scheduling approval, use a separate Linux process once each
   local morning. A possible starting choice is 14 closed days of overlap,
   one request per day and a 36-hour age limit. Choose dates and cap
   explicitly. A hypothetical systemd oneshot on Pete would use the existing
   service user, working directory and configuration with this invocation
   after replacing both placeholders.

   ```text
   ExecStart=/opt/myapp/shared/venv/bin/python -m pete_e.cli.jefit_daily PROFILE_ID DAILY_GRANT_UUID
   Restart=no
   ```

   A daily timer such as `OnCalendar=*-*-* 06:00:00 Europe/London` with
   `Persistent=false` avoids catch-up bursts. No unit is installed by this
   release. Keep the deadline signal available. Check exit status privately.
   No password, MFA prompt, PAT re-entry or review is needed per workout.
4. Until separate cutover, observations are shadow only. Follow the drain
   checklist above and bind the switch decision to this grant. Start the
   first reporting run after a full post-boundary day, on a fresh run date.
   Check a private summary and the authorized recent workouts report.
   An empty result is unknown. Exercise references are source IDs.
5. Disable the timer and use owner action `stop` before rotation, at expiry,
   or on a disputed save, scope, units or missing work. Revoke the old PAT
   and proof separately. Never edit the ledger. Renewal is a new bounded
   decision at version change or exhaustion, with a new timer grant ID.
   A fenced profile needs its own independent decision for the new grant.
