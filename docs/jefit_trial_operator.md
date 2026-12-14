# J06L · One controlled read on the Pete host

The operator confirmed the existing Elite account, read-only PAT,
Europe/London calendar and local save and correction policies. The
Postman comparisons in [v1.1](jefit_rest_contract_v1.md#j06v-extension-v11)
stand as operator evidence. There is no need to repeat them. This trial
checks Pete's own narrow read path. **Dates agreed privately. No trial has run.** The operator authorized one trial conditional on agreed dates and
secure local provisioning. No activation, cutover or scheduled work.

## Update an already prepared J06L checkout

Keep the original SSH account, private home, running trial container and
checkout. Do not repeat prepare. Start in the original trial directory.
Check for a clean tree, the original published J06L tip and unused status.
Stop if any check differs or a trial was attempted.

```bash
cd "$HOME/Pete-J06L"
git status --short
git rev-parse HEAD
bash scripts/jefit_trial.sh status
git fetch origin refs/heads/delivery/J06L-compat
git rev-parse FETCH_HEAD
```

Compare FETCH_HEAD with the published compatibility handoff SHA before
continuing. Check that the fetched commit is a descendant of the original
tip. The single-branch clone may lack a remote tracking branch for the fix.

```bash
git merge-base --is-ancestor HEAD FETCH_HEAD && git switch --detach FETCH_HEAD
```

Confirm the new HEAD and a clean tree. Then run
`bash scripts/jefit_trial.sh update`. This rebuilds the private package
and invokes only status. Check for no receipt, zero reservations, zero
unresolved and unused admission. Stop on any failure. No PAT is needed.
The trial database, private metadata and admission state must survive.

## Prepare without a token

Use a private, unrecorded interactive SSH terminal on the existing Ubuntu
Pete host. Use a trusted operator account with local Docker access and
a private home. Docker access is privileged. Keep the same account and
checkout for every step. Do not modify the running release or its venv.
Install prerequisites through normal host administration if unavailable.
The launcher needs Git, Bash, the project's locked uv version and Python,
a local Docker engine at /var/run/docker.sock, PostgreSQL 15 image access
and free disk for a separate database. Check host capacity first.

Use the verified delivery SHA from the handoff. Clone into a **new**
private directory. Never overwrite an existing checkout or trial.

```bash
umask 077
git clone --branch delivery/J06L-compat --single-branch https://github.com/ricwheatley/Pete-Eebot.git "$HOME/Pete-J06L"
cd "$HOME/Pete-J06L"
git rev-parse HEAD
```

Stop on a hash mismatch or local modifications. Then run

```bash
bash scripts/jefit_trial.sh prepare
bash scripts/jefit_trial.sh status
```

Preparation syncs a private .j06l-venv with the locked application, forces
a fresh project build, and starts a separate pete-j06l PostgreSQL container
published only on a random loopback port. It uses a new database, role
and random database key. It installs revision 46 there via the authoritative
runner. No service configuration, production DSN, application secrets,
cron, profile or production database are used. A second initialization is
refused. Initial status should show no receipt and unused admission.

The container and its data volume and ~/.pete-j06l must be kept together.
The database key is available to the Docker administrator. Restrict host,
Docker, backups and directory access accordingly. The JEFIT PAT never goes
to Docker. If preparation fails, stop and inspect the isolated environment
privately. Do not delete existing state to retry.

## Before the one live invocation

1. Agree two **adjacent historical London dates**, each with at least one
   known explicitly saved workout. Select only metric-labelled weight and
   reps or reps-only work with complete sets. Avoid midnight-spanning
   workouts. Do not alter workouts to meet these conditions. If there is
   no suitable pair, stop and separately review the experiment.
2. Privately establish the independent numeric account ID, current Elite
   and positive read-only issuance evidence for the exact PAT. Null or
   unclear scope must stop. No login, write test or extra identity GET.
   Have the known exercise-log and set counts for each saved session
   available from existing independent records. These stay on the host.
3. Verify clock, account budget and no outstanding throttles. Quiesce
   other account clients including Postman, probes and mobile activity
   for the applicable quota window and through the trial. Confirm at least
   three permitted reads remain within the next minute and any longer
   limits. The provider's numeric read limit is unverified in the guide.
   Three is a local ceiling. Do not infer it from write limits. Stop if
   headroom cannot be confirmed. Do not run another copy elsewhere.
4. Use a private TTY without terminal capture, debug tracing or recording.
   Do not put a PAT into a command, file, chat, screenshot or environment.
   Review retention of dates, account and receipts before proceeding.

## Run only after agreement

```bash
bash scripts/jefit_trial.sh run
```

Enter only the earlier agreed date and check the displayed pair. Enter the
independently confirmed numeric owner and hidden controls. For example,
a synthetic day with one six-exercise workout and 24 sets uses `6/24`.
Two synthetic workouts use `6/24 2/12`. Include warm-ups. The final
hidden prompt provisions the PAT in memory. Confirm the exact read-only
token and terms at the local approval prompt. Cancel with Ctrl-C on doubt.
No JEFIT request precedes that confirmation. No unattended execution.

The command checks the earlier date, later date and union in that order.
It never retries. It stops on the first anomaly, including an unexpected
empty one-day response. A successful result is `agreed`. This means
matching counts, owners, validated structure and exact overlapping trees.
It does not settle coverage, finality, units or deletion for other windows.
No workout enters Pete. Share only a reviewed outcome code and reservation
count. Do not paste terminal logs or private inputs.

## Stop and recover

From the same checkout, `bash scripts/jefit_trial.sh revoke` closes
admission and blocks subsequent sends. It cannot retract a request
already sent. Wait for the process to exit. Check
`bash scripts/jefit_trial.sh status` privately. A hard deadline may
terminate the process before a receipt exists. A consumed grant without a
receipt or an open reservation is uncertain. Never replay or reset.
A throttle persists its deadline. Missing Retry-After blocks indefinitely.
Investigate exposure privately and revoke the PAT at JEFIT if necessary.

After recording the outcome and draining the process,
`bash scripts/jefit_trial.sh stop` closes admission and stops only the
pinned trial container. It preserves the ledger and volume. No automatic
resume, recreation, purge, SQL downgrade or transfer to production.
Follow [recovery](durable_operation_recovery.md#j06t-trial-stop).
Review the result separately before considering any next step.
