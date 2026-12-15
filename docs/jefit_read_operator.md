# JEFIT training operations

Use schema revision `20261223_jefit_continuous` or later. The installation has
three scheduled read-only jobs. The Operations console can also dispatch an
isolated read. Scheduled health sync and message workers use local facts only. No scheduled worker should run the retired source,
including its catalogue imports or plan publication. Remove retired provider
settings from the application environment and any local dotenv file. Leave
historical tables, backups and source identity records intact.

## Before switching a profile

Back up PostgreSQL and protected credentials separately and verify a restore.
Drain any queued old imports, writes and sends. Keep the evidence, old plans,
catalogue, export receipts and backup volumes. Review the date range before
choosing the first authoritative local day. For example, run this on the
restored database before activation.

```sql
SELECT profile_id, min(date), max(date), count(DISTINCT session_id), count(*)
FROM archived_strength_sets GROUP BY profile_id;
SELECT min(date), max(date), count(*) FROM archived_daily_load;
SELECT profile_id, start_date, end_date, observed_at, session_count, coverage, omissions
FROM jefit_imports ORDER BY profile_id, revision;
```

Check for unique late legacy sessions against the account's saved workouts.
Resolve any interleaving in JEFIT first. The boundary partitions by source
midnight, with no fuzzy exercise-name matching. Earlier profile-owned sets
remain readable without secrets. Later archived rows stay stored but are excluded
from totals. Unowned logs remain a separate historical series. Never assign
them to a default user. Keep the boundary fixed on renewal.

## Deployment and custody prerequisites

1. Review the exact release and dependencies, ledger and revision 51 probes.
   Protect backup, proof and service data separately. Rehearse restoration
   including post-backup operations and retained targets. Obtain deployment
   and production migration authorization independently. Keep unrelated schedules and
   deliveries unchanged.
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
| `authorize-reads` | Requires explicit production read authorization. Confirm profile, connection, version, zone, first and last closed dates, rolling account limit, total request cap, maximum evidence age in seconds and offset-aware expiry no later than proof expiry. Coordinate all competing readers. Confirm the exact decision. This connects the staged source without calling JEFIT. |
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

## Daily operation

1. Authenticate with the owner action `stage` and the protected version above.
   Run `authorize-daily` for the same profile, timezone and connection. Specify
   a freshness allowance, rolling minute limit, grant expiry and overlap for
   recent edits. A 36-hour freshness allowance tolerates a delayed morning run.
   Daily grants require activation. They have no cumulative request allowance
   or calendar end date. Credential proof and permission still expire. Use
   only an account on which saved work and individual pounds are confirmed.
2. In the console, sign in as the owner who approved the daily grant.
   Open **Maintenance → Review JEFIT activation**. Compare the
   rolling overlap, most recent session import and last archived workout against
   the saved history. The console excludes dates that would hide an archived
   profile workout. No date is preselected. Enter the first
   authoritative local date and type `ENABLE JEFIT`. The isolated child checks
   the session, grant and credential proof again. Activation makes no network
   request to JEFIT. Reload the page after an uncertain response to verify the
   date before doing anything else.

   Alternatively, run `python -m pete_e.cli.jefit_operations activate-daily` as the approving
   owner. Enter the profile, connection, grant and first local JEFIT date.
   This inserts the immutable boundary and decision atomically. Repeating
   the same decision is safe. No shadow captures are promoted. A scheduled
   slot used in shadow remains spent. A manual job can make a fresh read.
3. Deployment installs three entries from `pete_e/resources/pete_crontab.csv`.
   If the host uses `PETEEEBOT_CRON_SOURCE`, include all three entries in that
   override. Verify the installed schedule with `crontab -l`. Remove any
   separate timers targeting these same reads. The dispatcher checks the
   profile clock hourly and starts one isolated process per activated grant
   at 01:00 for sessions, 01:05 for the routine and hourly at ten past from 01:10 through 23:10 for older history.
   When UK clocks go forward, sessions and the routine run at 02:00 and 02:05. When clocks go back, only the first 01:00 hour is used.
   After a successful current read the history job reads at most one missing
   interval per hour, newest first, up to 60 days or the grant’s per-read size,
   whichever is smaller. It stops at the confirmed boundary and skips covered
   intervals. History does not advance daily freshness. Check the Maintenance
   report for the earliest successful read and last history outcome.
   Staged accounts, shadow grants, stopped grants and rollbacks cannot run.
   Review Status after activation. In **Operations**, choose **Sync JEFIT Now**,
   enter the profile slug and confirm with `SYNC JEFIT`. **Run Sync** includes
   the same refresh before the other sources for activated profiles. Both use
   the approved window through yesterday regardless of the Days field, refresh
   the current routine and attempt one eligible history interval. The console
   queues activated profiles and polls the job page. At one request per minute,
   allow roughly two minutes plus any initial wait for a free slot. Each wait
   releases the database connection and rechecks the live job and permissions
   before the next request. An unresolved request or provider backoff stops
   the sequence. An unexpected routine response alone does not stop history.
   Check the job
   for each outcome. A new request can refresh again today. Reusing the command
   ID reuses the session and routine receipts. Shared rate limits, backoff and
   outstanding request checks still apply. A failed JEFIT refresh fails the
   combined job without retrying JEFIT or preventing other sources from running.

   To run the scheduled slots from the server, use the service user.
   Use the actual profile and grant UUID.

```bash
python -m pete_e.cli.jefit_daily PROFILE_ID DAILY_GRANT_UUID
python -m pete_e.cli.jefit_daily PROFILE_ID DAILY_GRANT_UUID --routine
```

The first reads closed days. The second reads `GET /api/v2/user/current-routine`.
All reads use the same account rate limit, stop policy, deadline and backoff. Replaying a
successful job on the same source date does not spend another request. An
owner may also use `import-routine` with a private, unmodified current-routine
response including exercise depth. Never commit the file.

4. Verify the commands, `pete status`, console Status and Plan, recent workouts
   and the first saved sets. Check the source timezone, kilograms and distinct
   session identities. Latest successful read, provider edit and recorded
   workout have separate timestamps. A successful empty read is healthy.
   Empty windows do not prove non-adherence. Timed holds do not add repetitions
   or external load. Records and progress apply only to the observed window.
   Coverage remains partial unless independently reviewed. Saved sessions are
   never a basis for automatically changing prescriptions.
5. Before rotation or on disputed work, use the owner action
   `stop` and separately revoke the PAT and proof. Keep the ledger. Unsettled
   attempts require [recovery](durable_operation_recovery.md). A new version
   requires a new daily decision. The scheduler discovers the activated grant.
   Stopped grants cannot publish prior snapshots. Re-read the desired history
   under the new grant. There is no automatic source rollback.

## Exercise labels

Some current-routine responses contain only an exercise ID. On read, the
dashboard fills missing names, primary muscle groups and input formats from
`pete_e/resources/jefit_exercises.csv`. Existing snapshots benefit without a
new read. A supplied exercise name takes precedence. Unresolved exercises keep
their JEFIT reference inside the expanded row.

The bundled lookup uses JEFIT's system library returned by `search_exercises`
on 15 December 2026. To update it, request the library with a limit above the
catalogue size, keep only unique `d_` IDs matching `local_id`, and sort by ID.
Use the trimmed name, first body part and input format. Never include custom
`u_` exercises, personal usage, popularity, or routine data in this file.
