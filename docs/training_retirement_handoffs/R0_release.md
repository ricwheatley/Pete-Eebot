# R0 · Verify a release from a phone

[Handoff](R0.md) · [Deployment runbook](../runtime_deploy_runbook.md) ·
[Schema recovery](../schema_management.md) · [Deploy script](../../pete_e/resources/deploy.sh)

**Owner review recorded in [R0](R0.md#closeout).** [PR #199](https://github.com/ricwheatley/Pete-Eebot/pull/199) merged at `0a03e9cf` with the owner page below. Earlier versions lack these checks.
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

Open **Account → Release checks** at `/console/release` in owner view.
After a separately approved deployment, refresh once the deploy job finishes.
The page is read-only and rate-limited. All timestamps on this page use UTC.
Observe normal jobs.
Do not trigger a deploy, retry, sync, notification, activation or retention action
to test a release.

| Check | What to look for | When to stop or record unknown |
| --- | --- | --- |
| Revision | Match Telegram “Deploy installed” time and eight-character SHA to the intended main commit. Correlate deployment job and any later runs in `/console/jobs` and `/console/history`. | Compare all 40 characters of Running build with the merge SHA. Missing stamp, mismatch or different instances returning different SHAs leave the release unverified. |
| Readiness | Check the final Telegram line and `/readyz` for HTTP 200 and healthy. `/healthz` is liveness only. | The script can finish successfully with “local readiness unconfirmed”. Treat this, a 503 or a timeout as unresolved. |
| Schema and providers | Check Database readiness for compatibility, current and required revisions and pending count. Compare against the merged manifest. Use `/console/status` for details. Check source freshness and last sync independently. Deep checks are rate-limited and may be cached. | Missing, stale or incompatible results require investigation. Public readiness omits revision. |
| Backups | Match Telegram local backup outcome to this deploy. Review `/console/maintenance/backups` storage and upload status, including warnings and timestamp if available. | Local failure blocks upgrade. Remote failure can continue with local only. Retention warning, disabled upload and verified upload differ. A restore still needs a separate rehearsal. |
| Schedule | Check Installed schedule for a fresh match to this build and compare the check time with Telegram. Review expected entries on `/console/scheduler`. | Mismatch, different build, stale (24h or more) or unavailable require investigation. Even a match cannot exclude later drift or a stopped daemon. |
| Outcomes | Check Latest jobs for the newest scheduled attempt and seven-day failure counts. In `/console/jobs` verify terminal status and time. Check history, alerts and expected recipient receipt separately. | A queued job, missing row or successful no-op cannot prove delivery. Never repeat an uncertain send. |
| Source | Compare Training sources and JEFIT freshness counts. Check the selected profile on Status and Plan. Inspect session sync, routine refresh and through-date separately. Use existing authorised state, morning and weekly reads where available. Compare dated sessions with the approved revision. | A routine list cannot prove dates or fleet-wide cutover. Missing days stay unknown. See [known conflicts](R0_inventory.md). |

Keep the next weekday daily, Sunday 20:30 local slot and next four-week
boundary **pending until observed**. Through R1 check the Sunday 16:25
calibration slot too. From R2 verify the calibration poll is absent and
no new Sunday review runs. Check one routine delivery,
expected report times, stale handling and absence of unintended new plans
for switched profiles. Do not share raw report content. The cloud session
cannot attest to private Telegram, installed jobs, backups or live data.

For [R3](R3.md), compare counts immediately before and after the upgrade.
Reconcile plans retired with the change in active plans behind a source
fence. Compare retired episodes with the change in active episodes.
Review remaining active records and global cycles separately. Do not infer
a profile from counts. Revision 57 requires a compatible application build.

## Recovery by failure

- **Deployment failed.** Save the target SHA, stage, time and job outcome.
  Check readiness and whether the old service still responds. Code checkout,
  the installed package, schema and running process may differ. If healthy
  enough to accept webhooks, prepare a reviewed compatible repair or revert
  through the normal pipeline with separate merge authority. Reverting #199 removes the page and deployment checks with no schema rollback.
  The private receipt may remain unused on disk. If stopped, defer recovery to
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

## Interpretation and follow-up

- Training sources groups active profiles by source selection. Before R2
  check actual dependence for profiles with local programming available.
  From R2 the same count is labelled “No JEFIT cutover recorded”. Commands
  are retired globally and retained plans no longer block report retries.
- The JEFIT denominators count connections on active profiles. They can differ
  from the number of profiles. Look at both sessions and routines. Recorded
  minimum timestamps omit missing values. Inspect missing or stale feeds on
  Status. The release page makes no provider request.
- Review unowned and inactive-profile plans, active episodes, jobs, locks,
  exports, pending delivery chunks and targets without a successful job.
  From R2 this count covers only retired programming requests. Counts include old failures and unattempted targets. Avoid
  inferring a queue length, identifying an owner from an aggregate, or
  automatically replaying a send. Latest jobs separates scheduler attempts
  from manual activity. Check every affected profile before global retirement.
- A missing value or unavailable panel is an open check. Hold further releases if
  running revision or schedule evidence cannot be established. Record a
  redacted outcome in the handoff. No new owner credentials or server setup
  should be necessary for the ordinary pipeline.

## With server access only

If the comparison is missing or stale, verify the running revision and the
installed package agree first. On the documented host, as the deployment
user with the same cron source settings, recheck using the verified SHA.

```bash
cd /opt/myapp/current
/opt/myapp/shared/venv/bin/python3 -I -m pete_e.cli.release_check "$(git rev-parse HEAD)"
```

This compares and updates the private receipt only. Exit zero means a match.
The helper never installs a schedule. For a mismatch, inspect deployment
configuration and the cron service on the host. Keep crontab contents private.
Repair through the normal release process. Check actual daemon operation,
restore rehearsals and broken webhook intake separately.
