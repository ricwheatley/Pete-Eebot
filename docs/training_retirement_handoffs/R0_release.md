# R0 · Verify a release from a phone

[Handoff](R0.md) · [Deployment runbook](../runtime_deploy_runbook.md) ·
[Schema recovery](../schema_management.md) · [Deploy script](../../pete_e/resources/deploy.sh)

**No production checks or deployment were performed for this audit.**
Use this after a separately authorised merge. Record only times, revisions,
outcomes and gaps. Keep credentials, webhook bodies, logs and personal evidence
out of cloud tasks and GitHub.

## Cloud session

1. Check the PR head, file list and checks on GitHub. Verify the current
   workflow matrix including secret scan, Python, PostgreSQL/schema and packaging.
   Record any missing, pending, failed or skipped runs. After merge, record the
   full resulting main SHA and check for newer pushes.
2. Trace the expected path. `api_routes/logs_webhooks.py` verifies the signed
   push, repository and ref. Delivery ledger, rate and job controls gate dispatch.
   Deployment locks, checks the configured remote, verifies ancestry on main
   and checks out the signed SHA. Acknowledgement only proves intake.
3. Expect frozen package install, dependency check, schema preflight, local
   backup, upgrade, schema verification, cron generation/activation, service
   restart and readiness. Match each stage to owner evidence below. A CI pass
   establishes only the tested build.

## Owner on phone

Use the existing authorised owner session in owner view. Observe normal jobs.
Do not trigger a deploy, retry, sync, notification, activation or retention action
to test a release.

| Check | What to look for | When to stop or record unknown |
| --- | --- | --- |
| Revision | Match Telegram “Deploy installed” time and eight-character SHA to the intended main commit. Correlate deployment job and any later runs in `/console/jobs` and `/console/history`. | A short SHA identifies a candidate. The running process has no verified full build identifier here. |
| Readiness | Check the final Telegram line and `/readyz` for HTTP 200 and healthy. `/healthz` is liveness only. | The script can finish successfully with “local readiness unconfirmed”. Treat this, a 503 or a timeout as unresolved. |
| Schema and providers | Owner `/console/status` → Health Checks → DB detail shows compatible schema head or mismatch. Compare with merged migrations. Check source freshness and last sync independently. Deep checks are rate-limited and may be cached. | Missing, stale or incompatible results require investigation. Public readiness omits revision. |
| Backups | Match Telegram local backup outcome to this deploy. Review `/console/maintenance/backups` storage and upload status, including warnings and timestamp if available. | Local failure blocks upgrade. Remote failure can continue with local only. Retention warning, disabled upload and verified upload differ. A restore still needs a separate rehearsal. |
| Schedule | Check Telegram cron stage and `/console/scheduler` expected enabled entries against [CSV](../../pete_e/resources/pete_crontab.csv). | Scheduler reads packaged CSV. No live crontab comparison. A successful install message cannot exclude later drift or a stopped daemon. |
| Outcomes | In `/console/jobs` open the relevant job and verify terminal status and time. Check history, alerts and expected recipient receipt separately. | A queued job, missing row or successful no-op cannot prove delivery. Never repeat an uncertain send. |
| Source | Check the selected profile on Status and Plan. Inspect session sync, routine refresh and through-date separately. Use existing authorised state, morning and weekly reads where available. Compare dated sessions with the approved revision. | A routine list cannot prove dates or fleet-wide cutover. Missing days stay unknown. See [known conflicts](R0_inventory.md). |

Keep the next weekday daily, Sunday 16:25 and 20:30 local slots, and next
four-week boundary **pending until observed**. Check one routine delivery,
expected report times, stale handling and absence of unintended new plans
for switched profiles. Do not share raw report content. The cloud session
cannot attest to private Telegram, installed jobs, backups or live data.

## Recovery by failure

- **Deployment failed.** Save the target SHA, stage, time and job outcome.
  Check readiness and whether the old service still responds. Code checkout,
  the installed package, schema and running process may differ. If healthy
  enough to accept webhooks, prepare a reviewed compatible repair or revert
  through the normal pipeline with separate merge authority. For this audit
  reverting tests/docs has no database effect. If stopped, defer recovery to
  server access and the runbook. A commit alone cannot restart the worker.
- **Preflight, backup, migration or verification failed.** Pause further
  releases. Determine the last verified migration and last good local backup.
  Preflight and local backup failures precede upgrade. Verification failure
  may follow a committed upgrade. With server access inspect the migration
  ledger and rehearse repair on an isolated restore. Prefer a reviewed forward
  fix. Never edit applied migrations, reset the database or assume reverting
  Python reverses SQL. Verify schema, schedules and readiness after recovery.
- **Webhook unavailable or no receipt.** Check main SHA, delivery status if
  authorised, job history and lock/duplicate evidence. Account for newer
  pushes. Do not blindly redeliver, bypass signature checks or use the console
  deploy button as a probe. If intake or the worker is down, restore service
  with server access before considering a separately authorised exact release.

## Remaining R0 work

A separate diagnostic PR should expose the running build SHA from immutable
installation metadata and report the last verified schedule comparison with
timestamp and explicit unknown/stale states. Distinguish install-time evidence
from current state. Use fixed deployment-side checks and a bounded owner-only
read model. No shell, command text, arbitrary paths/queries, secrets or health
payloads in the web surface. Reuse existing schema, job and backup evidence.
Test anonymous, non-owner, delegated view and machine denial, missing receipts,
mismatch and stale results. Rehearse on disposable infrastructure.

Before retiring globally also establish counts of active profiles by source,
unfenced dependencies, rollback, ambiguous plans and outstanding jobs under
appropriate owner authority. Unavailable checks remain open. Server-only
work includes verifying actual service/cron state if diagnostics cannot,
repairing broken intake and rehearsing recovery against protected backups.
