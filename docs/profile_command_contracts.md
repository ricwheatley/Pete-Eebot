# Explicit profile jobs, delivery and coordination

Step 16, 2026-12-13. This is the current command policy. It supersedes 12's
temporary global restrictions for the operations below. See also
[profile authority](profile_authority_contracts.md), [job recovery](durable_operation_recovery.md)
and [provider connections](provider_connection_contracts.md).

[18](compatibility_retirement.md) also closes mixed reads outside commands.
[R2](training_retirement_handoffs/R2.md) retires programming commands and
removes the active-plan dependency. Target identity, lock keys, calendars,
receipts and delivery protections remain in force.

## Selecting and recovering work

```bash
pete --profile-id 41 --request-key 63604295-63a3-4932-a922-6c8d30b968f2 sync --days 3
pete --profile-id 41 message --plan
pete profile-jobs retry 63604295-63a3-4932-a922-6c8d30b968f2
```

Use a fresh UUID for a new request. The CLI prints the retained UUID to stderr.
Global options precede the command. The adapter covers sync, Withings sync and
refresh, Apple ingest, message and morning-report. The Apple entry point uses
one authorized local selection. Direct connection management, explicit-ID
imports and export recovery, and strength-completion reporting keep their own
specific authority, receipts and leases. Schema, deployment, catalog maintenance,
credentials setup and host diagnostics remain installation operations.

Retired CLI calls and scripts fail before dispatch, including dry runs and
`profile-jobs scheduled sunday_review`. Old API and console routes check
authorisation and input before rejecting valid requests with HTTP 409
`programming_retired`. They cannot queue jobs. Do not retry historic plan,
assessment, adjustment, replacement or calibration requests.

Both HTTP mounts of POST /sync accept a profile slug
in the `profile` query parameter and a UUID in `Idempotency-Key`. Console
operations accept JSON `profile` or positive integer `profile_id` and optional
`request_key`. The form requires a slug and keeps a generated UUID across
transport failures on the same form when the browser supports randomUUID.
Save `X-Command-Target-ID` or the job's `command_target_id` for explicit
recovery. A correlation ID only traces calls. A new request without a key is
new work. Changed inputs under an existing UUID conflict. Completed HTTP
duplicates return 409 with the prior job ID. Local recovery returns the
successful receipt. Recover failed or abandoned attempts explicitly after
reviewing side effects. A retry can create a new job for the same target.
No worker blindly reconstructs old unscoped jobs.

The command repository serializes first use of a request UUID. It checks the
authenticated actor and active profile before recording the target and again
before job admission and execution. A missing selector on a compatible entry
point chooses the authorized active default once, otherwise the first authorized
active slug in sort order. Missing and unauthorized profiles share a denial.
A supplied selector must agree with the target. No settings-only jobs exist.

* Browser users need an active owner role or an active operator role plus live
  assignment. CSRF, confirmation and throttling still apply. Logout alone does
  not revoke an accepted job. Role loss, deactivation or unassignment blocks
  execution unless equivalent authority remains. Authority rows are held for
  the running transaction, so revocation waits for admitted work to finish.
* The primary API key needs command scope. Workers compare the saved credential
  fingerprint with their loaded configuration. Rotate and reload all workers
  together. Trusted CLI and scheduler principals use named local machine
  identities. Access to the local CLI is privileged.
* Execution rechecks the original principal even when a local operator requests
  recovery. A reassigned operator cannot use a previous job ID to read output.
  Console lists filter the latest requested window by current profile access,
  so pages can be short. Detail and polling repeat the check. Installation
  history, logs, deployment and old unscoped jobs keep global gates.
* Commands retain source IDs, profile calendar day and zone, authorized recipient
  IDs and exact inputs. New targets leave `initial_plan_id` null. Historical
  values and their restricted foreign keys remain intact. Changing or retiring
  a plan cannot invalidate a report, sync or delivery retry.
  Source selection cannot acquire a later binding. Missing,
  inactive, disconnected, mismatched or disabled sources fail the affected
  step under the existing source lease. Earlier commits may survive. Reconnect
  only the same attested identity. Optional unavailable evidence stays unavailable.

## Delivery and clocks

### First private recipient from a phone

1. Sign in as owner. Open **Account → Telegram delivery** in owner view.
   Check the exact profile. The page shows selection eligibility for new
   targets. It does not contact Telegram or expose Telegram identifiers.
2. If there is no recipient history and you personally control the configured
   private installation chat, choose **Send verification code**. Pete checks
   the bot identity and private chat with Telegram. Only a setup code and
   instructions go to that chat. Group chats are refused.
3. Enter the ten digits within five minutes in the same browser session.
   Type `LINK TELEGRAM` and choose **Link my private chat**. This authorises
   personal reports and supported inbound Telegram commands as your account
   for that profile. Do not share the code. Never approve someone else's request.
4. Check that a recipient is selected. New scheduled requests use the new
   binding. Old jobs preserve their original selection, even when empty.
   Review receipts before requesting any new delivery. Do not replay a
   failed send as a way to test the link.

The browser routes require an owner session. Writes require CSRF and are
rate-limited per account and client, with global limits. A ten-minute window
allows three code requests and five verification attempts per account.
The proof covers the session, account, profile, bot, private chat and a
five-minute time interval. Pete accepts the current and previous intervals.
It stores no challenge. The first binding consumes setup for that profile,
including after revocation. Existing bindings and other recipients require
server review. The browser cannot choose an arbitrary destination.

### Server administration

Bind the application user and private Telegram sender after verifying both
identities and the bot. The last two arguments must match. Revocation is
permanent for that recipient UUID. Rebinding creates a new identity.

```bash
pete profile-jobs recipient-bind PROFILE_ID USER_ID BOT_ID TELEGRAM_USER_ID CHAT_ID
pete profile-jobs recipient-revoke RECIPIENT_UUID
```

Only one active assignment per profile, bot and chat is allowed. The application
user must be active and able to read that profile. The bot verifies its identity
with getMe. Use `/summary slug` or `/sync slug` in a
private chat. An inbound sender additionally needs live command authority.
Only that retained recipient can receive its reply. A revoked sender cannot
start a retry. Bot and update ID determine a stable UUID, even if the local
offset is lost. The listener persists the offset after target creation and
before dispatch. A crash in between can require recovery by target ID.
Unauthorized updates and obsolete commands such as `/lets-begin` advance the offset without creating work or sending a reply.

Other sends use the authorized recipients captured at selection. Each delivery
rechecks the exact active assignment, user, profile and bot. No destination
falls back to TELEGRAM_CHAT_ID. The first body per message type is immutable.
Each 4,000-character chunk has a durable pending record before transport.
Acknowledged chunks are skipped. A missing acknowledgement leaves an unknown
outcome and stops automatic resend. Review the journal and destination manually
before deliberately issuing new work. This favors avoiding duplicates over
guaranteed delivery. No recipient or a revoked recipient fails a required send.
Profile alerts use the same routing and remain best effort. Installation health
and deployment notifications retain their existing host destination.

The bundled cron polls every minute. Due slots are weekdays at 05:40 for the
three-day sync with three attempts followed by the morning report, Sunday at
20:30 for the plan message. The 16:25 calibration slot is retired. Startup sync is a separate
reboot trigger, at most once per local day. Each active profile gets an
independent UUID derived from slot, profile and local date. Polling catches
missed slots through the end of that day. Once a job exists for the slot,
further polls skip it, including after failure. Use explicit recovery.
Each invocation enumerates profiles serially and continues after individual
errors. Separate workers can run independent profiles concurrently.

Command-relative dates use the retained profile day, including across midnight,
DST or later zone edits. Explicit dates remain explicit. Provider day boundaries,
Apple export labels and evidence compatibility still follow the bound source.
A retry cannot renew the seven-day observation clock by replaying the same
Wger import. The exact import ID derives from target, connection and window.
An export key combines target, plan and week within the retained connection.
The [export journal](wger_export_contracts.md) and [evidence rules](wger_evidence_contracts.md)
remain authoritative. Only the immutable legacy Wger slot executes.

## Coordination and rollout

| Protected work | PostgreSQL boundary and reason |
| --- | --- |
| Admission and job completion | Short advisory lock 1600160017 serializes conflict checks. Durable profile locks share the worker/token heartbeat, takeover and terminal transaction. Global high-risk work conflicts with all profiles. |
| Sync, reporting and delivery | Transaction lock (160016, profile ID) serializes work for the same profile. A shared 1600160016 barrier conflicts with exclusive installation job execution. The child owns its own barrier, checks job/token/expiry and reloads the target. A live transaction can outlast an expired heartbeat. |
| Provider and token operations | Source row NO KEY UPDATE serializes fetch, credential refresh, ingestion, disconnect and source-owned decisions. Existing plan leases, per-intent state and identity-registration locks protect shared accounts and external writes. |
| Shared analytics | 1600160018 serializes shared daily-summary, body-age and materialized-view refreshes. These retained tables cannot supply command personal facts. |
| Telegram updates | 1600160019 serializes polling the shared bot in addition to the local file lock. The durable update identity also protects against offset replay. |
| Schema and compatibility | The authoritative runner retains its schema advisory lock. R4A removes the standalone generation lock with its only callers. Drain old workers before switching versions. |

Install revision `20260910_explicit_profile_commands` via the [runner](schema_management.md).
Existing jobs and plans remain unassigned to commands. No connection, grant,
recipient or historical ownership is inferred. Provision recipients before
enabling scheduled sends. Size PostgreSQL for long execution transactions,
nested source/plan leases, short journal writes and heartbeats. The application
pool now allows 32 connections per process. Retained messages, recipient IDs,
job output and command records are sensitive. Restrict database and backup access.
For rollback pause triggers and drain workers, reconcile external effects, then
restore a matched pre-upgrade backup and release if necessary. Database restore
cannot undo a provider mutation or Telegram send. No deployment or live account
verification was performed.

## J02 · Retained JEFIT selection

The existing provider map freezes the JEFIT UUID with the command. A retry
cannot pick up a later binding. The identity probe rejects context changes,
reloads the persisted target and checks the exact profile and source under
the source lease. It holds live actor, profile and assignment checks through
the request. Default changes cannot move it. Outside command scope trusted
callers must give an explicit profile or connection. There is no JEFIT job.

## J03 · Storage test scope

Only the offline harness prepares `jefit_evidence_offline` with ISO date
parameters `start` and `end`. The [storage boundary](jefit_evidence_contracts.md)
requires this exact retained selection under lease on every attempt. No job
or dispatch support exists. An observation receipt grants no execution,
provider access, delivery, coverage or completion authority.

## J04 offline import

In the synthetic harness only, use prepare_offline_jefit_import with the
explicit principal, persisted profile and aware instant. Select initial
(default 90 dates), daily (7), weekly (30) or range (inclusive start and
end). Adjust initial_days, daily_days or weekly_days within 1–366 dates.
A range also has a 366-date maximum. Resolve relative dates in the bound
source zone once. Keep the independent profile calendar and exact start
and end on the J03 target. Reject ambiguous or nonexistent boundary midnights.

Pass its ID, registry, protected test credentials and offline reader to
provide_offline_jefit_import. Invoke with the selected profile_id or inject
as offline_jefit_import into the test daily service. All JEFIT coverage stays
unverified. The optional step reports failure independently after other
sources and refresh. No CLI, dispatch, schedule or production registration.

After a lost acknowledgement reuse the target ID. Recheck retained authority
and source under lease even on replay. A committed attempt including failure
returns the same withheld receipt without transport or updates. If the database
transaction rolled back, a retry can read again within the same command
phase. The J06 rollback marker closes imports. For a new observation after
correction or restored access select a new target. Never change earlier command inputs or bypass
disconnect. Preserve the database, credentials and history together on recovery.

## J06 offline commands

New requests store the rehearsal or rollback phase and boundary date in
immutable actor metadata alongside the existing authority. Absence means
pre-switch. Recheck on identity reuse, admission, worker execution under
the profile barrier and retained JEFIT access. A phase mismatch conflicts
even for a previously successful command. Receipt visibility remains
subject to existing authorization. Never change a scheduled slot key to
evade a conflict.

Allow only scoped health sync, local daily and morning previews, Sunday
review without strength work, and the explicit synthetic observation
harness before rollback. Deny plan, adjustment, repair, export, replacement,
Wger sync and resend paths. No new scheduler registration. Daily health
success is independent of unavailable JEFIT. The shared warehouse refresh
is skipped because scoped reporting derives from owned source rows.

## J06V synthetic verification

The retained offline command still pins calendar dates and returns the
original immutable receipt. A test may inject the [data-only reader](jefit_rest_contract_v1.md#j06v-extension-v11)
on a fresh capture. Wire seconds derive from the same bound source calendar.
No existing command becomes a live request or a completion decision. Review
requires the current authorized offline target in the rehearsal phase, an
exact source and window, and a separate synthetic approval. A future trial
needs its own command and explicit authorization.

## J06T isolated command

The internal synthetic TrialCommand retains jefit_trial_read with an
explicit profile, connection, actor, request UUID, credential version,
protocol version, expiry, rate, three-attempt cap, zone and dates. The
immutable registry supplies account identity. Require pre-fence phase.
No nested invocation, ordinary profile-job retry, HTTP, CLI, scheduler,
message or generic dispatch. Existing offline operations stay offline.

A committed outcome can be inspected by replay through the original
authorized target and inactive source, without reusing any network grant.
A changed target conflicts. An interrupted sequence cannot resume. Only
a separately approved fresh UUID could run a new experiment, subject to
all outstanding account blocks. See [recovery](durable_operation_recovery.md#j06t-trial-stop).

## J06L standalone operator entry

The [launcher](jefit_trial_operator.md) supplies the J06T ports only for
a fresh isolated trial database and local operator. Explicitly select the
seeded profile by literal slug and matching London zone there. Never use
the production default or configure a user-selected DSN. The sole live
invocation consumes its grant before registration. After interruption
use status, never generic retry or a replacement UUID. No job registration.

## J06A retained capture

Only the unregistered JefitReadiness.capture service admits `jefit_capture`.
It retains actor, request UUID, profile, connection, calendar, local date,
inclusive closed source dates, read grant and rolling minute limit. The
grant fixes one credential version, expiry, maximum date span and freshness
ceiling. No automatic selection, nested invocation, generic retry or schedule.
The command rechecks assignment and phase under the command barrier and
source lease. A post-fence capture requires a separate decision and dates
wholly on or after the fence. Rollback blocks both capture and selection.

One reservation precedes one GET. Replay returns the stored withheld receipt
after live checks. A prior reservation without an import cannot resume.
The account budget spans token rotations on the same ledger. Reserve pool
capacity for the command, lease and independent ledger transaction. External
clients and the isolated trial database cannot automatically share this
budget. Exclude competing readers or coordinate them before any activation.

## J06B owner commands

The private console binds a live authenticated owner, including configured
MFA, to the J06A service. Stage, authorize, capture and review are distinct
operations. An approved read decision is restricted to the issuing owner,
one generation, inclusive closed dates, absolute expiry, maximum age,
rolling account rate and cumulative request count. Only a new reservation
spends the cap. Competing commands serialize through the shared account
lock. There is no extra fetch for verification or reporting. Neither a
trial grant nor a legacy read grant without limits is sufficient.

The dedicated capture rechecks its immutable target, phase, bounds, source,
grant, proof and committed pending ordinal before one fixed TLS request.
No generic retry, message, schedule or cutover route is registered. Stop and
status remain available after proof loss. See the [runbook](jefit_read_operator.md).

## J06C interrupted capture

The shared account lock now excludes new reservations when any previous
operational capture lacks its import, even after a separately committed
429 deadline passes. The guard applies across request IDs, processes,
grant changes and credential rotation. Trial attempts without imports
remain valid by design. A settled capture with its immutable import can
still return a retained receipt without another send. A new command remains
subject to all limits and authorization. Never resubmit an uncertain read.

## J06D daily command

Only a standalone local system actor named jefit-daily may exercise a daily
policy. The owner grants it once. The retained operation stays jefit_capture
with exact dates, grant, rate, pinned source, profile, calendar and phase.
The target UUID is UUIDv5 of grant and ISO source run date. Resolve yesterday
and clip the rolling start to the grant and any switch. Revalidate under
lease before dispatch. Never replay across phases or borrow a manual grant.
No generic job, web, message or existing schedule gains provider access.
