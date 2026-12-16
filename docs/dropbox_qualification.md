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
| Backup jobs | `resources/pete_crontab.csv` weekly and approval-gated daily jobs, `resources/deploy.sh`, manual runs and owner Maintenance call `scripts/backup_db.sh`. `scripts/upload_backup_to_dropbox.py` validates a complete encrypted set, creates only child folders, adds immutable timestamped files, then overwrites latest via small uploads or session start/append/finish. Size, path and Dropbox block hash are checked. |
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
7. Reconcile in owner Maintenance. Version 2 binds the entire state and plan
   to the reviewed identity. Unscoped state supplies only a bounded proposed
   policy. The first save archives the previous JSON under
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
Keep those files isolated and remove the new pin from older strict settings.

## Residual risks

The private filesystem, owner CLI and independent pin are trusted. Protect
against coordinated rollback of configuration and state. Use a single host
or storage with reliable shared flock and atomic rename semantics. A crash
during first enrollment can leave an unreferenced protected credential file.
Quarantine it under owner review before retry. Dropbox path operations cannot
atomically compare the parent folder ID and commit a write. Rechecks reduce
this race but cannot undo earlier writes if another actor changes the folder
mid-batch. Keep writers exclusive and investigate partial sets. Extra metadata
calls increase latency and rate-limit exposure. No development test establishes
actual production grants, access mode, quota, team policy or live restore
readiness. Those remain release gates.

## Qualification evidence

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
