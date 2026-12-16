# Dropbox Multi-Workspace OAuth release review

**Target 10 June 2027 · owner decision pending.** The initial workspace at
`08cf0dbbc13fa6d06b990066873ded0e50c859ed` predated provider connections and
backup rotation. A clean fast-forward to fetched main reconciled it with
`b1e42c2253e393541c161600c8127a3f9536ee88`, exactly the audit revision.
Review the candidate relative to that commit. No production app settings,
credentials or remote files were changed.

## Decision and entry-point inventory

The two authorities have different lifetimes. A profile may switch between
direct delivery and Dropbox without changing where the installation stores
its encrypted backups. A server backup can contain many profiles. It has
one separately enrolled destination and no profile selector. Never match
sources by email, name, path alone, app key or possession of a token.

| Surface | Entry points and authority |
| --- | --- |
| Configuration | `.env.sample`, `config/config.py`, `get_env`, `scripts/check_auth.py`. Global app key, secret and refresh token are optional inputs to explicit Apple binding only. The local check reports presence without proving health. `logging_setup.py` tags Dropbox logs. |
| Connection management | `cli/messenger.py` registers `cli/connections.py`. `application/provider_connections.py` constructs SDK clients for current-account discovery and rooted metadata for both private source folders during bind, rotate and reconnect. `domain/provider_connection.py`, `infrastructure/connection_repository.py` and `connection_credentials.py` retain UUIDs, profile/provider, account, namespace and legacy reservations, leases and protected per-UUID files. Disconnect retains ownership. |
| Reads and ingest | `application/composition.py`, `infrastructure/di_container.py`, `application/apple_dropbox_ingest.py`, `profile_command_dispatch.py`, CLI, web commands and scheduled sync select a bound source. `infrastructure/apple_dropbox_client.py` constructs the SDK on open/reload, checks account and namespace, uses PathRoot.root as before, checks both folder IDs, lists pages and downloads direct children. `apple_health_ingestor.py`, `apple_ingest_coordinator.py` and `apple_writer.py` keep grouped checkpoints and observation ownership. `apple_push.py` and the console Apple view retain direct ingestion and Dropbox rollback. |
| Status | `cli/status.py`, API status through `application/api_services.py`, `web_console.py` and `coach_quality.py` report provider or stored data health. ChatGPT worker reports and examples are consumers only. `tests/test_dropbox.py` formerly had a standalone access-token listing probe. It now makes only synthetic calls. |
| Backup authority | `scripts/dropbox_destination.py` is a trusted local owner command. `infrastructure/backup_destination.py` is the only backup SDK constructor. It requests the approved scopes, discovers account, root and home namespace IDs and private folder metadata. `dropbox_identity.py` validates opaque IDs for both lanes. The pin covers the UUID, IDs, canonical path, app-key digest, reviewed access mode and default rooting policy. No team-root header is added. |
| Backup jobs | `resources/pete_crontab.csv` weekly and approval-gated daily jobs, `resources/deploy.sh`, manual runs and owner Maintenance call `scripts/backup_db.sh`. `scripts/upload_backup_to_dropbox.py` validates a complete encrypted set, creates only child folders, adds immutable timestamped files, then updates latest using the reviewed revision or creates it with strict conflict checks. Both small and session uploads enforce this rule. Size, path and Dropbox block hash are checked. |
| Retention | `api_routes/web.py` owner routes under `/console/maintenance/backups`, the backups and maintenance templates, `infrastructure/maintenance.py`, `backup_report.py` and `backup_retention.py` cover job status, preview, explicit approval, pause, backup now, quota, recursive inventory, revision downloads, retained anchor verification, automatic pruning and revision-conditional file deletion. Existing owner, global command, CSRF, rate, confirmation and preview-owner checks remain in place. |

Paths without a top-level prefix are under `pete_e`. The initial schema,
`20260907_profile_provider_connections.sql` and later provider constraints remain
authoritative. This change adds no DB migration, backfill or source slot.
Keep normal CI and the tracked deploy preflight, local backup, upgrade, verify,
cron and readiness sequence.

## Rollout

1. Before deployment record the intended connection UUIDs, provider IDs,
   namespace IDs, folder IDs and checkpoints in a protected operator record.
   Preserve the existing credential stores, encryption key, local backups and
   retention JSON separately. Pause pruning and quiesce old writers during
   cutover. Plan for a local-only backup interval. Keep cloud upload disabled
   until enrollment. An unenrolled upload fails even with old environment tokens.
2. Have the owner inspect the **current** Dropbox App Console app and grant.
   Record app key fingerprint, App Folder or Full Dropbox access, selected
   account ID, both namespaces, original folder and scopes. Require
   `account_info.read`, `files.metadata.read`, `files.content.read` and
   `files.content.write`. The SDK requests this subset on refresh. The
   application checks any returned scope list before the SDK accepts a token.
   Scope omission is treated as unchanged under RFC 6749 §5.1. The
   account API does not report the app's access type. The operator must
   verify the mode against the console and the original path before approval.
   App Folder paths remain relative to the app folder. Full Dropbox keeps
   the prior SDK default. Never prepend a team path or create a substitute
   folder to fix a lookup failure.
3. Use a dedicated offline grant where possible. For transition the owner
   may explicitly stage the existing grant after reviewing it. Place only
   `app_key`, `app_secret` and `refresh_token` in a service-owned mode 0600
   JSON object outside the checkout and backups. Preserve the old grant
   until both lanes are independently verified. Revoking a shared grant
   may affect both. Never pass tokens in flags, logs or tickets.
4. Run from the installed release checkout under the service identity with
   its venv and reviewed environment exported. Use one private mode 0700
   BACKUP_ROOT shared by API, jobs and deploy. Set DROPBOX_BACKUP_DIR to the
   exact existing folder. Generate one UUID and keep it for both commands.
   Substitute the reviewed access mode if needed.

```bash
cd /opt/myapp/current
. /opt/myapp/shared/venv/bin/activate
set -a
. /opt/myapp/shared/.env
set +a
id=$(python -c 'import uuid; print(uuid.uuid4())')
candidate=/protected/backup-candidate.json
mode=app-folder
python -m scripts.dropbox_destination discover --local-id "$id" --access-mode "$mode" --candidate "$candidate"
```

5. Compare the printed fields with independent records. The app digest is
   SHA-256 of the JSON-encoded app key including quotes. Stop on discrepancies.
   Record the owner's decision and the printed digest. Enrollment repeats
   discovery and requires the reviewed digest. It refuses replacement.

```bash
pin='<owner-reviewed digest>'
python -m scripts.dropbox_destination enroll --local-id "$id" --access-mode "$mode" --candidate "$candidate" --approve "$pin"
export DROPBOX_BACKUP_PIN="$pin"
python -m scripts.dropbox_destination check
```

6. Persist that pin in shared configuration and securely escrow it separately.
   Set BACKUP_CLOUD_UPLOAD=1 and configure the existing encryption key. Apply
   through normal release procedures. Recheck as the service account.
   `check` reads authenticated metadata without writing Dropbox files.
   Maintenance displays the local identity and historical results. Neither
   a previous upload nor a credential file proves live authorization.
7. Configure [retention v3](#retention-v3) before starting writers. Reconcile
   in owner Maintenance. Version 2, older unscoped records and stale copies of
   this destination's state can supply only a bounded proposed policy. The first save archives the previous JSON under
   `.retention-archive-*.json`. No fingerprints, quota, verified records,
   tokens or approval carry over. Inspect a new preview against known files,
   including complete legacy sets proposed for deletion. Stop if provenance
   is uncertain. Follow [rotation](runtime_deploy_runbook.md#dropbox-rotation)
   only with separate deletion approval. Approval can delete immediately.
   The retained set must decrypt and its dump catalog must validate. Missing
   or foreign state leaves automatic pruning off.
8. After separate operational authorization, test a fresh backup, restore a
   complete timestamped set into an isolated database and verify schema and
   sample records. A verified upload with incomplete retention (exit 23)
   requires inventory review before retry. A failed off-site upload leaves
   local backups intact and warns on deploy. Local dump or encryption failures
   still block deployment. Confirm both Apple delivery modes independently.
   Record evidence and obtain the owner's separate OAuth release decision.

## Recovery

Stop schedulers and pause pruning before recovery. Verify the restored DB with
`pete-schema verify`. Compare provider reservations, active profile, UUID,
folder IDs and checkpoints to the incident record. Never rebind an existing
source, infer ownership from email, or overwrite a newer credential with a
snapshot. Escrow connection files from PETEEEBOT_CONNECTION_SECRETS_DIR
(default `~/.config/pete_eebot/connections`) separately. The encrypted env
and database set alone cannot restore these grants.

For Apple Health stage a trusted credential object or newly authorised grant
for the same account. Use `pete connections rotate dropbox UUID --credentials-file /protected/apple.json`
or `reconnect` for an intentionally disconnected source after approval.
Both authenticate the account and check namespace and both private folder IDs
before activation. Check the scheduled connection with `pete status`. For
other profiles verify the exact UUID through the reviewed reconnect and
subsequent authorised ingestion. Resume direct feeds or follow
[direct delivery rollback](runtime_deploy_runbook.md#direct-apple-health-delivery).

For backups preserve `.dropbox-destination.json` and the independent pin.
Recover the matching manifest from reviewed escrow if needed. Install a
fresh or reviewed replacement with
`python -m scripts.dropbox_destination rotate --candidate /protected/backup-candidate.json`
then run `check`. Never copy a credential envelope over the active
`.dropbox-UUID.json`. The replacement must match the full identity. Busy
operations refuse the shared lock. Retry after completion. For a genuinely
different destination stop all writers, preserve the old root offline and
use a fresh private root, UUID, discovery and review. Never restore approval
from a snapshot of uncertain age. Quarantine suspect JSON before a fresh
preview. For rollback disable cloud upload and stop retention jobs before
reverting code. Older releases can use global tokens and unscoped state.
Keep those files isolated. Remove unsupported settings from older strict
configurations, including DROPBOX_RETENTION_AUTHORITY_DIR and, if unsupported,
DROPBOX_BACKUP_PIN. Never let old code interpret a v3 ledger.

If retention state is unreadable, leave pruning off. Inspect the private backup
directory and preserve the file or link itself for investigation. Use a clean
state and a fresh preview if provenance is uncertain. Never make an untrusted
approval authoritative by changing its file permissions. Backups reject an
existing timestamp folder, a shared latest file and a changed latest revision.
Preserve partial sets and retry with a new timestamp only after review.

## Retention v3

**Upgrade requires renewed approval.** Quiesce older workers and pause pruning.
Keep existing destination enrollment, IDs, credentials, encrypted sets and
Apple Health connections. No database migration is needed. Before starting
the new API, cron or deploy backup process, provide one private absolute
DROPBOX_RETENTION_AUTHORITY_DIR for all three, such as
`/opt/myapp/shared/retention-authority`. Use mode 0700 and the same service
UID as BACKUP_ROOT. Its parent must exist. The default is a sibling of
BACKUP_ROOT named `.pete-retention`. The directory itself cannot be a symlink
or inside BACKUP_ROOT. Choose independent persistent storage excluded from
backup, restore and release replacement. Maintain one active installation per
destination with a single shared backup lock. Avoid mixed-version writers.

The authority module `pete_e/infrastructure/retention_authority.py` keeps a
receipt per destination fingerprint. Each save makes the previous receipt
unusable, publishes a fresh generation of the ledger, then publishes the
matching receipt. Each replacement uses file and directory fsync. The receipt
binds the generation, full state digest and the ledger's filesystem device,
inode and change time. Restoring copied files, replacing the ledger, editing
permissions or migrating filesystems can therefore require review. Only trust
a matching current pair. Never copy a receipt from backup, regenerate a receipt
for an old ledger or edit either file to reactivate pruning.

A preview belongs to its owner and expires after 30 minutes. Another preview,
pause, verified upload or consumption invalidates it. Approval and automatic
cleanup persist a suspension before destructive work. Only the running
operation can use its single-use in-memory authorization. Successful completion
records the enabled policy. Interruption after suspension leaves pruning and
extra daily runs off. Review Maintenance after exit 23. If a record is unsafe
or unreadable, stop workers, preserve suspect files separately, and start with
a clean directory and a fresh owner preview. Never recover by restoring both
records. To roll back, disable uploads, stop old and new workers, and isolate
the ledger and receipts before applying the earlier release.

### Concurrent Dropbox changes

Rotation fingerprints now include the timestamp directory ID. Inventories
require the private directory entry. Changed or missing managed sets block the
automatic batch. Pete preflights the retained anchor and proposed removals,
then checks the retained files again for each deletion. Each delete uses a
revision condition, checks the current receipt and checks the private parent
and enrolled root before and after the call. The same parent checks surround
downloads, small uploads and each upload session step. Both upload phases
re-read committed file IDs, revisions, paths, hashes and sizes before proceeding.
SDK retries for rate limits and server errors are disabled for backups so a
retry cannot silently bypass verification. Allow for extra metadata requests
and a longer run. Keep other writers out during the maintenance window.

If an external change is detected after a commit, the already accepted write
or deletion may remain. Pete stops the batch and does not attempt a compensating
write. Preserve the complete timestamped anchor, inspect Dropbox history and
the exact partial set, reconcile manually under owner authority, then run a fresh
preview. Never assume latest is a consistent set after an interruption.

## Residual risks

The private filesystem, owner CLI and independent pin are trusted. Protect
against coordinated rollback of configuration and state. An exact whole-system
snapshot rollback preserving filesystem metadata and the independent receipt,
or an actor controlling both stores, cannot be detected by local software.
Keep the receipt outside that rollback domain and quarantine it after host recovery. Use a single host
or storage with reliable shared flock and atomic rename semantics. A crash
during first enrollment can leave an unreferenced protected credential file.
Quarantine it under owner review before retry. Dropbox path operations cannot
atomically compare the parent folder ID and commit a write. Rechecks reduce
this race but cannot undo earlier writes if another actor changes the folder
mid-batch. Keep writers exclusive and investigate partial sets. Extra metadata
calls increase latency and rate-limit exposure. No development test establishes
actual production grants, access mode, quota, team policy or live restore
readiness. Those remain release gates.

## Original candidate evidence

Local implementation review traced all four SDK constructors and checked
the staged changes for schema, authority and deployment drift. No independent
human approval is implied. The following checks used Linux and Python 3.12.

- `tests/dropbox_accounts.py` supplies synthetic Dropbox SDK account, root,
  folder and file responses. A and B have the same email and display name
  and different Dropbox IDs and namespaces. Only the SDK transport/client
  is substituted in the qualification cases.
- `test_same_email_dropbox_lifecycle` in the PostgreSQL provider suite bound
  two permitted profiles and ingested the same export path with distinct
  metric values. After the first ingest the second cutoff stayed unchanged.
  The test checked changed email, unchanged UUID and checkpoint, existing
  client reload, wrong-account rotation and reconnect, and a matching
  credential envelope containing the wrong token.
- `tests/test_dropbox.py` exercised the actual backup discovery, pin, lock,
  credential install and runtime checks. Rejected identities recorded zero
  create, upload and delete calls. Tests also cover scope loss, revocation,
  persistence failure, legacy reconciliation, cross-destination approval,
  concurrent rotation and preview during chunked upload, and exit 23.
  `tests/test_backup_retention.py` and `tests/test_maintenance.py` retain the
  independent inventory, anchor, revision, authority and deploy contracts.
- The workspace PostgreSQL 15 lanes passed 16 schema and 280 other existing
  integration tests during development. With the frozen dependencies the
  focused provider and direct Apple suites passed 19 tests including the
  new same-email case. Counts overlap. Ruff passed on changed Python files,
  mypy passed its 17-file configured boundary, and Bash syntax passed.
- A separate disposable PostgreSQL 15 drill used real pg_dump, pg_restore
  and OpenSSL with a synthetic row and a temporary key. The deploy backup
  encountered an unenrolled destination before any Dropbox request, recorded
  failure, retained latest.dump and exited successfully with a warning.
  Decryption matched the local archive byte for byte. A second empty database
  restored the archive and returned the original value 2718. This exercises
  local recovery and the deployment warning path only.
- With uv 0.13.4, lock verification, frozen installation and pip check passed.
  The final `pytest -m 'unit or contract'` run passed 2,283 tests with one
  pre-existing VO₂max conditioning skip. The installed-artifact lane passed
  its wheel, source distribution and out-of-checkout checks. The CI Python
  version matrix remains a release check.

## Adversarial review of ccea742

The review compared the candidate to the original qualification criteria and
rechecked SDK constructors, configuration and credential lookup, callers,
retention state and the deployment barrier. The inventory above still applies.
No changes to connection cardinality, migration history, deployment order or
owner permissions were needed.

| Finding | Correction and evidence |
| --- | --- |
| A successful token response could report fewer permissions than requested. The SDK discarded that field. Apple clients also requested the default grant. | Both lanes request explicit scopes. A response hook rejects any reported shortfall. The pinned SDK test replaces only HTTP transport, checks the submitted scope list, decodes a team account with different home and root namespaces, verifies no path-root override and refuses a reduced grant before replacing credentials. |
| The upload checked privacy after a write, could overwrite a shared latest file and reused existing timestamp directories. The SDK omits explicit sharing flags by default. | Both branches are inspected before writes. File metadata and retention inventory request explicit membership. Child IDs are checked before upload and again before session commit. Existing latest files use revision-conditional updates. New files use strict add. Four unsafe preflight cases recorded zero writes. |
| The verified client forwarded arbitrary paths inside its SDK method allowlist. | Explicit methods enforce the enrolled path boundary and require a deletion revision. Tests cover a sibling prefix, traversal, root creation and missing revision. |
| A restored state file could be a link, have unsafe permissions or enable pruning with a truthy string, missing approver or wrong folder. | Owner-only regular-file reads and validation reject these five cases. The backup lock is no longer opened with truncation. Maintenance labels old job results and flags unreadable state. |
| Apple discovery and runtime checked different subsets of folder metadata. The original reload test rewrote just the token payload. | Both paths now check the canonical folder path, ID and privacy. PostgreSQL coverage replaces a folder and swaps complete credential envelopes across same-email profiles. |
| Existing automatic-pruning tests did not switch accounts between checking the candidate and issuing deletion. | A synthetic test drives the automatic path through encrypted anchor verification with a local catalog probe. The identity changes after metadata lookup. No delete reaches the transport and incomplete retention remains recorded. |

The service account, local state and separately held pin remain trusted.
At b1d882a the checks detected unsafe files and inconsistent records but could
accept an older approval for the same destination. The v3 receipt above
addresses that finding.
Quarantine restored approval state and renew owner review. Additional metadata
checks increase API costs. Dropbox cannot transact the complete upload or
prune batch together with all identity checks.

### Review rerun and release gates

| Local check | Result |
| --- | --- |
| Frozen unit and contract suites on Python 3.11, 3.12 and 3.13 | 2,295 passed on each version, one existing VO₂max skip per version |
| PostgreSQL 15 on Python 3.12 | 16 schema and 281 application tests passed, including same-email ingestion, credential swaps and direct Apple delivery |
| Installed artifact on Python 3.12 | One passed, including wheel and source distribution checks |
| Python 3.11 branch coverage | 69% overall against 66% minimum, 100% on all 18 protected files |
| Lock, pip check, changed-file Ruff checks, configured mypy, Bash syntax and diff whitespace | Passed |
| Local deploy and encrypted restore drill | Unenrolled destination warned without Dropbox contact. Local dump matched decryption byte for byte and the restored database returned 2718. |

The pinned SDK emitted UTC deprecation warnings on newer Python versions.
No live provider was exercised. Before release, the owner must compare the
production app access mode and granted scopes to the reviewed app, confirm
the original location and independent identity pin, authorize enrollment and
verify the actual destination. An authorized off-site backup and restore
drill is still required. Leave pruning disabled pending separate reconciliation
and approval. The owner retains the decision to enable Multi-Workspace OAuth.

## Retention v3 adversarial evidence

Follow-up to `b1d882a`. No production service, Dropbox account, grant or
remote file was used. The test suite substitutes Dropbox transport or SDK
responses and performs all destructive cases on synthetic inventories.

| Scenario | Observed outcome |
| --- | --- |
| Replay a previously enabled ledger after pause, restore both historical files, remove the receipt, or present v2 state | No managed set or approval was inherited. A new upload did not delete any file. A new preview could be requested. |
| Replay an unexpired preview with unchanged inventory, reuse a suspended cleanup or fail between state publications | Old tokens and disk-restored cleanup attempts were rejected. Only the live operation could consume its authorization once. |
| Change the last candidate folder, retained anchor, receipt or approval deadline during review | The whole batch stopped before its first delete. |
| Replace a managed folder before automatic rotation, or switch account, child folder or authority just before deletion | The synthetic client recorded no deletes and automatic pruning remained off. The unchanged control completed and retained its approval. |
| Replace a directory after one deletion or while uploading | The post-call check stopped subsequent deletes or uploads. The partial cleanup remained suspended. Upload tests covered small files and session start, append and finish. |
| Use independent Python processes outside the checkout | The installed package accepted current synthetic state, observed a pause, then rejected copied historical state both alone and with its matching historical receipt. |

The frozen unit and contract suites passed 2,317 tests per interpreter on
Python 3.11, 3.12 and 3.13 with one existing VO₂max skip each. Python 3.11
coverage was 70% with all 18 protected files at 100%. Installed artifact,
dependency checks, Ruff, configured mypy and Bash syntax passed. The local
encrypted restore drill retained its deployment warning with an unenrolled
destination, matched the decrypted dump byte for byte and restored the
synthetic value 2718 into a second disposable PostgreSQL database.

The final isolated PostgreSQL rerun passed all 16 schema tests and 281
application integration tests. All Dropbox responses were synthetic.
