# Runtime & Deploy Runbook (Phase 0 Source of Truth)

Last audited: 2026-08-22.

This runbook documents **what currently exists in this repository** for runtime, deploy, migrations, and ops checks.

Before exposing a host to production traffic or making a material production
change, complete `docs/production_readiness_checklist.md` and record signoff
with `docs/production_readiness_signoff_template.md`.

## Supported Deployment Profiles

Supported today:

- **Production/reference:** native Python virtual environment on an Ubuntu host, with cron/systemd orchestration and Postgres reachable from the host.
- **Local development database:** `docker compose up -d db` for Postgres only.

Not supported today:

- A containerized Pete-Eebot application image. The legacy Dockerfile was retired on 2026-05-15 because it copied paths that no longer exist (`migration.py`, `knowledge`, `integrations`) and the image was not part of the active production deploy chain.

## 1) Runtime/Deploy Topology Audit

### 1.1 CLI entrypoints

- Installed CLI command: `pete` (from `pyproject.toml` -> `pete_e.cli.messenger:app`).
- Daily JEFIT dispatch runs through `python3 -m pete_e.cli.jefit_schedule` and
  its `--routine` and `--backfill` variants. See [grant activation and verification](jefit_read_operator.md).
  The migration and restart do not issue account grants.
- Main automation commands in active cron CSV:
  - `pete profile-jobs scheduled startup` after reboot
  - `pete profile-jobs scheduled daily` for weekday sync and the 05:40 local report
  - `pete profile-jobs scheduled message_resend` for Sunday 20:30 local delivery
  - R2 removes the Sunday calibration poll through the bundled CSV. Check the generated schedule before rollout and verify the installed receipt afterwards.
  - `pete telegram --listen-once --limit 5 --timeout 25`
  - `python3 -m scripts.heartbeat_check`
  - `scripts/backup_db.sh`

### 1.2 Cron + systemd hooks

- Cron source of truth is `pete_e/resources/pete_crontab.csv`.
- Cron install/render path:
  - `scripts/install_cron_examples.sh`
  - `python -m pete_e.infrastructure.cron_manager --write --activate --summary`
- Service health path:
  - `scripts/heartbeat_check.py` checks `peteeebot.service` via `systemctl is-active`
  - If down, it runs `sudo -n /bin/systemctl restart peteeebot.service` and sends Telegram alert.
- Deploy path also restarts `peteeebot.service` from `pete_e/resources/deploy.sh`.

### 1.3 API service startup path

- ASGI app module: `pete_e.api:app` (FastAPI).
- Router composition happens in `pete_e/api.py`.
- Webhook deploy trigger endpoint: `POST /webhook` in `pete_e/api_routes/logs_webhooks.py`.
- Structured JSON log schema and request/job triage workflow: `docs/logging_observability.md`.
- Webhook streams at most `PETEEEBOT_WEBHOOK_MAX_BODY_BYTES`, validates HMAC,
  then requires a unique delivery ID, `push`, immutable configured repository
  ID, exact `refs/heads/main`, non-deletion, and a valid `after` SHA. Invalid
  signed semantics are rejected without creating a job.
- Production startup should bind the app to localhost behind the TLS reverse
  proxy:
  - `uvicorn pete_e.api:app --host 127.0.0.1 --port 8000`
- Do not bind production Uvicorn to `0.0.0.0` or a public interface. A
  private-network bind is allowed only for an explicitly documented private
  ingress hop where host firewall rules block direct internet access to the app
  port.

### 1.4 DB migration path

- `pete_e/migrations/manifest.json` is the authoritative ordered/checksummed history.
- `petee_schema_migrations` is the database revision ledger.
- `pete-schema status|preflight|upgrade|verify` is the only supported apply path.
- `init-db/` intentionally has no executable SQL; development reset is a separately
  named, guarded command.
- Existing untracked installations use the backup-first baseline procedure in
  `docs/schema_management.md`; deployment refuses to infer or replay their state.

---

## Existing host upgrade to uv 0.13.4

Before merging the new lock, coordinate the tool change with the release.
The stable wrapper runs the deploy script from the incoming commit. The
older checkout requires uv 0.12.5, so avoid other deployments during the
change. Keep the application venv and the independent tool venv separate.
After release approval, run as the deployment user outside the checkout.

```bash
cd /opt/myapp/shared
./uv-tool/bin/python -m pip install --upgrade 'uv==0.13.4'
./uv-tool/bin/uv --version
```

Confirm the version and update any explicit EXPECTED_UV_VERSION override
before the main push. If reverting the release, restore the corresponding
tool version before deploying the older checkout. Do not change the schema
or activate new jobs for this dependency update.

## 2) Local Development Run Steps

1. Provision the pinned uv tool and create the application venv.

```bash
python3 -m venv /opt/myapp/shared/uv-tool
/opt/myapp/shared/uv-tool/bin/python -m pip install uv==0.13.4
python3 -m venv /opt/myapp/shared/venv
```

2. Install the frozen runtime graph and package non-editably.

```bash
/opt/myapp/shared/uv-tool/bin/uv lock --project /opt/myapp/current --check
UV_PROJECT_ENVIRONMENT=/opt/myapp/shared/venv \
  /opt/myapp/shared/uv-tool/bin/uv sync --project /opt/myapp/current \
  --frozen --no-dev --no-editable --reinstall-package pete-e
/opt/myapp/shared/uv-tool/bin/uv pip check --python /opt/myapp/shared/venv/bin/python
```

3. Start local Postgres with Compose (optional local path in repo). Compose intentionally starts only Postgres; run the app from the host virtual environment.

```bash
docker compose up -d db
```

4. Validate Settings without printing the resolved connection string, then run
   the authoritative migration and verification commands. `DATABASE_URL` is
   authoritative when supplied; a complete `POSTGRES_*` set is the alternative.

```bash
python -c "from pete_e.config import settings; assert settings.DATABASE_URL is not None"
pete-schema status
pete-schema upgrade
pete-schema verify
```

5. Sanity check integrations and service health.

```bash
python -m scripts.check_auth
pete status
```

6. Run primary local workflows.

```bash
pete sync --days 1 --retries 1
pete morning-report
pete message --summary
```

---

## 3) Production Service Run Steps (current repo-aligned model)

Assumed host layout used by deploy scripts:

- `/opt/myapp/shared/.env`
- `/opt/myapp/shared/venv`
- `/opt/myapp/shared/uv-tool/bin/uv` (uv 0.13.4)
- `/opt/myapp/current` (git checkout)

### 3.1 API service (manual start command)

```bash
cd /opt/myapp/current
set -a && . /opt/myapp/shared/.env && set +a
/opt/myapp/shared/venv/bin/uvicorn pete_e.api:app --host 127.0.0.1 --port 8000
```

The production default is loopback-only Uvicorn. Use the same host/port in the
systemd unit unless a reviewed deployment note documents a private-network-only
exception. The app port must not be reachable directly from the public internet.

### 3.2 Reverse proxy and network boundary

Production internet exposure must go through a maintained TLS reverse proxy such
as Caddy or Nginx:

- Public ingress serves HTTPS on `443`; port `80` is used only for ACME
  validation and HTTP-to-HTTPS redirect.
- The proxy forwards to `http://127.0.0.1:8000`.
- The host firewall permits public access only to intended ingress ports,
  normally `80/tcp` and `443/tcp`; `8000/tcp` remains loopback-only or blocked
  from every public interface.
- TLS certificates are automatically renewed and renewal failures are monitored.
- HTTP requests redirect to HTTPS before reaching the app.
- HSTS is enabled after HTTPS has been verified stable. Set
  `PETEEEBOT_ENABLE_HSTS=true` for app responses, or enforce an equivalent
  `Strict-Transport-Security` header at the proxy.
- The public-edge proxy overwrites XFF with `$remote_addr`; it does not append
  attacker input. The reference app setting trusts only its loopback nginx peer:
  `PETEEEBOT_TRUSTED_PROXY_CIDRS=127.0.0.1/32,::1/128`. With an upstream load
  balancer, nginx must trust only that balancer via its real-IP module, resolve
  recursively, and still send the resolved address as a newly constructed XFF.
- `/readyz` is unauthenticated but returns only coarse local DB/schema readiness.
  It never calls external providers. Detailed operational dependency names and
  errors remain behind authenticated `/api/v1/status` and `/console/status`.

Set conservative proxy limits. Use route-specific exceptions only when an
operator workflow really needs them:

- Request body size: default to `1m` generally and `256k` for both webhook route
  aliases. The application independently enforces the same webhook bound before
  buffering or parsing.
- Request headers: cap total header size to a small operational value such as
  `8k` to `16k`.
- Header/body receive timeouts: keep short, for example `10s`.
- Upstream connect timeout: keep short, for example `5s`.
- Upstream read/send timeout: `60s` is enough for read/status/API-action calls.
  If command endpoints such as `/sync` are intentionally
  exposed through the proxy, configure route-specific timeouts at or above the
  app command timeout (`PETEEEBOT_SYNC_TIMEOUT_SECONDS`, default `300s`, and
  `PETEEEBOT_PROCESS_TIMEOUT_SECONDS`, default `900s`) or keep those commands
  available only through trusted local/operator access.

### 3.3 Cron schedule install/refresh

```bash
cd /opt/myapp/current
set -a && . /opt/myapp/shared/.env && set +a
/opt/myapp/shared/venv/bin/python3 -m pete_e.infrastructure.cron_manager --write --activate --summary
```

### 3.4 Heartbeat service check (ad hoc)

```bash
cd /opt/myapp/current
set -a && . /opt/myapp/shared/.env && set +a
/opt/myapp/shared/venv/bin/python3 -m scripts.heartbeat_check
```

---

## 4) Deploy Flow Summary

Current deploy chain in repo:

1. Webhook bounds the body, verifies HMAC, and requires the configured immutable
   repository ID, exact main push semantics, delivery ID, and valid `after` SHA.
2. API process atomically inserts the unique delivery ID and signed
   repository/event/ref/SHA identity before it creates a fenced durable job/lock
   and invokes the validated
   `/usr/local/sbin/peteeebot-dispatch-deploy` helper.
3. The helper starts `peteeebot-deploy@<job-id>.service`. This independent unit
   takes over the claim and heartbeats while it runs `DEPLOY_SCRIPT_PATH`; it is
   not part of the API unit's cgroup.
4. Stable wrapper script (`/opt/myapp/scripts/deploy.sh`, from `pete_e/resources/deploy-wrapper.sh`) does:
   - verifies `origin` has the configured expected repository URL
   - fetches only `refs/heads/main` into the origin tracking ref
   - verifies the signed SHA exists and is an ancestor of fetched main
   - `git reset --hard "$GITHUB_COMMIT_SHA"`
   - `git clean -fdx`
5. Wrapper executes tracked deploy script `pete_e/resources/deploy.sh` with `SKIP_GIT_UPDATE=1`.
6. Tracked deploy script does:
   - validates `.env`, venv, pinned uv, `pyproject.toml`, and `uv.lock`
   - stamps the verified checkout with the selected SHA and build time for inclusion in the installed wheel
   - rejects a stale `uv.lock`, then exact-syncs its frozen runtime subset into the shared venv with `--no-dev --no-editable` and forces `pete-e` to reinstall from the selected commit
   - checks the installed dependency graph with `uv pip check`
   - runs a read-only schema preflight
   - requires a new local PostgreSQL dump and checks its archive catalog
   - applies pending migrations with the migrator role
   - verifies head and essential schema through the runtime role
   - refreshes cron via `pete_e.infrastructure.cron_manager`
   - compares installed cron with the generated schedule and records an owner-only receipt
   - restarts `peteeebot.service` and probes local readiness
   - sends the commit, backup outcome and readiness result to Telegram
7. The independent worker survives the restart, records success/failure, and
   deletes its fenced operation lock atomically with the terminal transition.

This is an ancestry policy, not a mutable-tip policy: a later normal main update
does not change the selected commit. A force-push that makes the signed SHA no
longer reachable from fetched main causes deployment to fail closed.

### Release evidence

Open **Account → Release checks** in owner view. See the
[phone checklist](training_retirement_handoffs/R0_release.md) for interpretation.
The tracked script writes `pete_e/resources/build.txt` after exact checkout.
The normal clean checkout removes any prior generated stamp. Package data
includes it in the frozen reinstall. The API captures this identifier once
on import, even when the working tree is subsequently updated. A build
without a valid stamp displays Unknown. This identifies the serving process.
Other workers need independent checks. This assumes the trusted deployment pipeline.

After successful cron activation, the isolated installed CLI performs
`crontab -l` with a five-second timeout as the deployment user. It compares
bytes with the existing renderer and atomically replaces
`~/.local/state/pete_e/schedule.check` (mode 0600). Only the build identity,
timestamp and match result are stored. The API and deploy units both run
as `deploy`. Keep that shared home and the existing cron source settings.
Different builds, invalid receipts and read errors cannot produce a match.
Comparison failure warns without changing restart or readiness policy.
A failure to install cron still stops deployment. This adds no cron job,
environment variable, database migration, unit or wrapper change.

One-time systemd installation/validation:

```bash
sudo bash /opt/myapp/current/pete_e/resources/install-systemd-units.sh
sudo systemd-analyze verify /etc/systemd/system/peteeebot.service \
  /etc/systemd/system/peteeebot-deploy@.service
sudo visudo -cf /etc/sudoers.d/peteeebot-deploy
sudo systemctl enable --now peteeebot.service
```

The installer only reloads unit definitions; it does not start or restart a
service. `peteeebot-deploy@.service` deliberately has no enablement target,
`PartOf=`, or `BindsTo=` relationship.

The first-rollout sequence, crash/retry policy, and exact controlled Ubuntu
restart verification are in `docs/job_ownership_deployment_runbook.md`.

---

## 5) Backup/Restore Quick Commands

### 5.1 Backup now

```bash
cd /opt/myapp/current
set -a && . /opt/myapp/shared/.env && set +a
/opt/myapp/current/scripts/backup_db.sh
```

### 5.2 Restore latest local dump

```bash
cd /opt/myapp/current
set -a && . /opt/myapp/shared/.env && set +a
export PGPASSWORD="$POSTGRES_PASSWORD"
pg_restore -h "$POSTGRES_HOST" -p "$POSTGRES_PORT" -U "$POSTGRES_USER" \
  -d "$POSTGRES_DB" --clean --if-exists --no-owner \
  /opt/myapp/backups/postgres/latest.dump
pete-schema verify
```

### 5.3 Decrypt cloud backup artifact before restore (if encrypted upload used)

```bash
openssl enc -d -aes-256-cbc -pbkdf2 \
  -in postgres_latest.enc \
  -out latest.dump \
  -pass file:/path/to/backup-key
```

---

## 6) Smoke-check Commands After Deploy

Run in order. These checks deliberately exercise both the local app port and
the public HTTPS proxy path.

```bash
cd /opt/myapp/current
set -a && . /opt/myapp/shared/.env && set +a
PUBLIC_BASE_URL="https://ops.example.com"
```

```bash
/opt/myapp/shared/venv/bin/pete status
```

```bash
/bin/systemctl is-active peteeebot.service
```

```bash
/opt/myapp/shared/venv/bin/pete sync --days 1 --retries 1
```

```bash
/opt/myapp/shared/venv/bin/pete telegram --listen-once --limit 1 --timeout 10
```

```bash
curl -sS -H "X-API-Key: $PETEEEBOT_API_KEY" "http://127.0.0.1:8000/status?timeout=5"
```

```bash
curl -fsS -i "http://127.0.0.1:8000/healthz"
curl -fsS -i "http://127.0.0.1:8000/readyz?timeout=5"
```

```bash
curl -fsS -i \
  -H "X-API-Key: $PETEEEBOT_API_KEY" \
  -H "X-Correlation-ID: smoke-$(date +%Y%m%d%H%M%S)" \
  "http://127.0.0.1:8000/api/v1/status?timeout=5"
```

Confirm the response includes `X-Correlation-ID` and `X-Request-ID`. Command endpoints return the same headers on errors, including `429` rate-limit and `504` timeout responses.

Verify the public HTTPS path through the reverse proxy:

```bash
curl -fsS -D - -o /dev/null "$PUBLIC_BASE_URL/healthz"
```

```bash
curl -fsS -i \
  -H "X-API-Key: $PETEEEBOT_API_KEY" \
  -H "X-Correlation-ID: smoke-public-$(date +%Y%m%d%H%M%S)" \
  "$PUBLIC_BASE_URL/api/v1/status?timeout=5"
```

Confirm the public responses use HTTPS, include the expected security headers,
and include HSTS once production HTTPS is stable:

```bash
curl -fsS -D - -o /dev/null "$PUBLIC_BASE_URL/healthz" | grep -Ei \
  '^(strict-transport-security|content-security-policy|x-content-type-options|x-frame-options|referrer-policy|permissions-policy):'
```

Include the public coarse readiness probe in the HTTPS smoke transcript:

```bash
curl -fsS -D - -o /dev/null "$PUBLIC_BASE_URL/readyz?timeout=5"
```

Confirm direct public access to the app port fails from a network outside the
host:

```bash
curl --connect-timeout 5 -sS -i "http://<public-host-or-ip>:8000/healthz"
```

This last command should fail to connect or time out. A successful response
means Uvicorn or the firewall/proxy boundary is exposed incorrectly.

Prometheus-compatible metrics are exposed on the versioned metrics endpoint:

```bash
curl -fsS -H "X-API-Key: $PETEEEBOT_API_KEY" \
  "http://127.0.0.1:8000/api/v1/metrics"
```

The scrape includes guarded job latency/counts, job failures, retry counters, and latest dependency health gauges. Prometheus scrape jobs should send the machine key as `X-API-Key` and target `/api/v1/metrics`.

Durable command execution uses `application_jobs` for status/history and `application_operation_locks` for the shared high-risk lock. Command audit events are also persisted to `web_console_command_history`, linking request ID, job ID, user, auth scheme, command, outcome, client identity, and a redacted safe summary. Inspect `/console/jobs` for execution state and `/console/history` or `/console/history.json?q=<request-or-job-id>` for searchable recent command audit history. Structured `AUDIT` and `JOB` log lines remain a secondary diagnostic stream for correlation and raw incident timelines.

Daily operators can use `/console/operations` to preview the morning report
without sending it or send it via Telegram after typing `SEND MORNING REPORT`.
Both paths accept the same optional date override as `pete morning-report --date`;
failed attempts surface request/job IDs for lookup in Jobs, History, and Logs.

---

## 7) Security Operations

### 7.1 Browser session hardening

Browser users authenticate with `/auth/login`, receive an HTTP-only session cookie, and must send the readable CSRF cookie value back in `X-CSRF-Token` for state-changing requests. Session cookies should stay secure in production:

```bash
PETEEEBOT_SESSION_COOKIE_SECURE=true
PETEEEBOT_SESSION_COOKIE_SAMESITE=lax
PETEEEBOT_SESSION_COOKIE_DOMAIN=
```

Failed login attempts are tracked per normalized login and client address inside the API process. Defaults:

```bash
PETEEEBOT_LOGIN_RATE_LIMIT_MAX_ATTEMPTS=5
PETEEEBOT_LOGIN_RATE_LIMIT_WINDOW_SECONDS=300
PETEEEBOT_LOGIN_LOCKOUT_SECONDS=900
PETEEEBOT_LOGIN_BACKOFF_BASE_SECONDS=1
```

The first failures return normal authentication errors, immediate retries are backed off with `429`, and repeated failures lock the login/client tuple temporarily with `Retry-After`.

### 7.2 First owner bootstrap and local recovery

Browser owner accounts are created from the host shell only. There is no public
HTTP route for first-owner bootstrap.

Before starting the web console for the first time, verify schema head and create
one owner:

```bash
pete-schema verify
pete bootstrap-owner --username ric --email ric@example.com --display-name "Ric"
```

The command prompts for the password with hidden input and confirmation. For
non-interactive provisioning, pass the password through an environment variable
instead of putting it on the command line:

```bash
PETEEEBOT_BOOTSTRAP_OWNER_PASSWORD="$(pass show peteeebot/browser-owner)" \
  pete bootstrap-owner --username ric --email ric@example.com --display-name "Ric"
```

`pete bootstrap-owner` always creates the account with the `owner` role, hashes
the password through the application password helper, rejects duplicate
usernames/emails, and refuses to run once an active owner already exists.

Lost owner password recovery is also shell-only:

```bash
PETEEEBOT_RESET_OWNER_PASSWORD="$(pass show peteeebot/browser-owner-new)" \
  pete reset-owner-password --login ric@example.com
```

That command only targets existing active owners, updates the password hash, and
revokes that owner's browser sessions. It emits an `AUDIT` checkpoint named
`owner_password_recovery` with the local CLI actor, target owner identity, reset
outcome, and whether sessions were revoked. It never logs the submitted password
or the resulting password hash.

Verify the reset audit record before handing the account back:

```bash
jq -c 'select(.tag=="AUDIT" and .checkpoint=="owner_password_recovery")' \
  /var/log/pete_eebot/pete_history.log
```

If the account is temporarily locked by failed login throttling, either wait
`PETEEEBOT_LOGIN_LOCKOUT_SECONDS` or restart the API process to clear the
in-memory throttle state after verifying the reset.

Owners can manage routine browser users from `/console/admin` after signing in.
The page lists users, creates users, assigns roles, deactivates users, and resets
MFA for locked-out owner/operator users. These actions require an active owner
session, a CSRF token, and write an `AUDIT` operator-command event.

Owner/operator users can enroll optional MFA from `/console/security`. The flow
returns a TOTP secret, an authenticator URI, and one-time recovery codes. After a
valid 6-digit TOTP confirmation, future logins require either a current TOTP
code or one unused recovery code. Store recovery codes in the same password
manager as the browser account password. If recovery codes are lost, an owner
can reset MFA for the affected user from `/console/admin`.

### 7.3 CORS and security headers

CORS is fail-closed by default. Leave `PETEEEBOT_CORS_ALLOWED_ORIGINS` empty for same-origin browser deployment. If the UI is served from a separate origin, set an explicit comma-separated allowlist:

```bash
PETEEEBOT_CORS_ALLOWED_ORIGINS=https://ops.example.com
PETEEEBOT_ENABLE_HSTS=true
```

The API applies baseline response headers: `Content-Security-Policy`, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`, and production HSTS.

### 7.4 Machine API-key scope

`PETEEEBOT_API_KEY` is for machine actors only, such as private GPT actions, internal automation, and smoke checks. It is accepted only on the explicit machine API route set documented in `docs/api_endpoint_inventory.md`; browser auth endpoints such as `/auth/login`, `/auth/logout`, and `/auth/session` do not accept it.

Browser users should use session cookies and RBAC. Read-only users can read summaries/plans/logs; command endpoints such as `/sync` and nutrition writes require an `operator` or `owner` session. Machine API-key calls remain available for the listed machine endpoints and are not treated as browser users.

### 7.5 Machine API-key rotation

Use this procedure whenever the key may have leaked, after changing GPT/action clients, and on a regular maintenance cadence.

1. Generate a new high-entropy key on the host:

```bash
python - <<'PY'
import secrets
print(secrets.token_urlsafe(48))
PY
```

2. Update `PETEEEBOT_API_KEY` in `/opt/myapp/shared/.env`. Do not commit the value.
3. Update every machine client that sends `X-API-Key`, including private GPT action configuration, Postman/local smoke-check environments, and trusted automation.
4. Restart the API service so the new environment is loaded:

```bash
sudo systemctl restart peteeebot.service
```

5. Verify the new key and confirm the old key fails:

```bash
curl -i -H "X-API-Key: $PETEEEBOT_API_KEY" "http://127.0.0.1:8000/api/v1/status?timeout=5"
curl -i -H "X-API-Key: <old-key>" "http://127.0.0.1:8000/api/v1/status?timeout=5"
```

The first call should return `200`; the old key should return `401`.

### 7.6 Retired planner settings

R4C ignores the [nine retired planner keys](planner_feature_flags.md).
Leave the shared environment in place during upgrades. No manual restart
or flag change is required. Check private scripts for removed planner
imports and the retired `strength-completion reassess` command.

### 7.7 Optional multi-profile foundation

The coached-person profile layer is optional. Existing single-user deployments
continue to use the `USER_DATE_OF_BIRTH`, `USER_HEIGHT_CM`,
`USER_GOAL_WEIGHT_KG`, and `USER_TIMEZONE` settings as the default profile
facts. The profile foundation is part of authoritative schema head. Verify it
before enabling database-backed profile metadata:

```bash
pete-schema verify
```

The migration does not rewrite or split existing training, nutrition, Withings,
Apple, or wger data. See `docs/multi_profile_migration_note.md` for apply,
rollback, and future profile-scoping guidance.

---

## 8) Stale Commands / Drift Found During Phase 0 Audit

### 8.1 Retired container app image

- Removed the legacy app `Dockerfile`.
- Removed the Compose `app` service that built the stale image and then idled with `tail -f /dev/null`.
- Kept `docker-compose.yml` as the supported local Postgres helper.
- If a containerized app profile is needed later, create a fresh Dockerfile around the packaged project (`pyproject.toml`, `uv.lock`, `pete_e/`, and `scripts/`) and define a real API/worker command instead of restoring the old migration-image assumptions.

### 8.2 Disabled/missing cron scripts

The following entries exist in cron CSV but referenced scripts are missing in this repo snapshot:

- `python3 -m scripts.log_rotate` (**missing `scripts/log_rotate.py`**)
- `python3 -m scripts.check_for_updates` (**missing `scripts/check_for_updates.py`**)
- `python3 -m scripts.full_backup` (**missing `scripts/full_backup.py`**)
- `python3 -m scripts.cleanup_old_backups` (**missing `scripts/cleanup_old_backups.py`**)

Current replacement guidance:

- Use `scripts/backup_db.sh` for operational backups (already present and wired).
- Keep the corresponding cron rows disabled until replacement scripts are added.

---

## 9) Alert Response Playbooks

Pete-Eebot emits alert events through structured logs, Prometheus metrics, and Telegram when `PETEEEBOT_ALERT_TELEGRAM_ENABLED=true`.

Runtime alert controls:

```bash
PETEEEBOT_ALERT_TELEGRAM_ENABLED=true
PETEEEBOT_ALERT_DEDUPE_SECONDS=3600
PETEEEBOT_STALE_INGEST_ALERT_DAYS=3
PETEEEBOT_REPEATED_FAILURE_ALERT_THRESHOLD=3
```

`PETEEEBOT_ALERT_DEDUPE_SECONDS` must be non-negative (`0` disables dedupe),
`PETEEEBOT_STALE_INGEST_ALERT_DAYS` must be at least `1`, and
`PETEEEBOT_REPEATED_FAILURE_ALERT_THRESHOLD` must be non-negative (`0` disables
the repeated-failure alert). These values are parsed once by Settings at
startup; invalid values stop startup instead of falling back silently.
Existing deployments that set only `APPLE_MAX_STALE_DAYS` retain that value as
the stale-ingest alert threshold; `PETEEEBOT_STALE_INGEST_ALERT_DAYS` takes
precedence when explicitly set.

Alert metrics:

- `peteeebot_alert_events_total{alert_type,severity,outcome}` counts emitted and deduped alerts.
- `peteeebot_alert_active{alert_type,severity}` marks the latest in-process active alert state.

Structured alert logs use `tag=ALERT`, `event=alert_event`, `alert_type`, `severity`, `dedupe_key`, and a safe `summary` object. See `docs/logging_observability.md` for the full schema.

### 9.1 Severity mapping and response expectations

| Severity | Meaning | Response expectation |
| --- | --- | --- |
| `P1` | Automation cannot be trusted or an auth token is unrecoverable without action. Examples: no ingest baseline at all, ingest stale for 7+ days, repeated failures continuing well past threshold, invalid refresh token. | Acknowledge immediately during waking hours. Stop relying on generated coaching output until status is green or the incident is understood. Rotate/reauth/fix before the next scheduled report. |
| `P2` | Core workflow degraded but diagnosis can start from the console. Examples: ingest stale for 3-6 days, Withings/Dropbox/JEFIT auth check reports token expiry, sync/message command failure streak reaches threshold. | Investigate same day. Use console Status, Logs, and Operations pages to isolate source and run one confirmed remediation command if appropriate. |
| `P3` | Warning-level degradation or early signal. Examples: lower freshness threshold in a test profile, transient alert before repeated-failure threshold escalates. | Review during next operating window. Watch for repeat alerts or worsening readiness/source quality. |

### 9.2 No-shell incident diagnosis

Use these steps when you only have browser/API access:

1. Open `/console/status`.
2. Check **Health Checks** for failed dependencies. A provider detail containing `expired`, `unauthorized`, `invalid_grant`, or `invalid refresh` maps to an auth-expiry incident.
3. Check **Sync Freshness** for `Last data date`, `Stale days`, `Reliability`, and `Completeness`.
4. Check **Last Sync Outcome** for source-level failures. The failed source narrows the next action.
5. Open `/console/history` and search by request ID, job ID, command, user, or outcome to confirm which operator command ran and whether it was accepted, rejected, queued, or failed.
6. Open `/console/logs?lines=200`. Filter for `ALERT`, `ERROR`, `failed`, the alert `dedupe_key`, or a visible request/job ID. Use `GET /api/v1/logs?lines=200` only when a raw API response is easier.
7. If the fault is stale ingest or a transient source failure, use `/console/operations` to run a confirmed sync once.
8. Re-open `/console/status` and confirm readiness, freshness, and last sync source statuses.
9. If the alert remains P1/P2 after one confirmed remediation attempt, avoid repeated manual commands and move to shell/operator access or provider reauthorization.

For an `apple_push` alert, use [Apple Health delivery status](/console/maintenance/apple)
in Owner view. Compare **Last attempt** and **Last accepted** for each feed
with Health Auto Export's activity log. A server sync cannot make the phone
send an export. See [direct delivery](#direct-apple-health-delivery).

### 9.3 Stale ingest playbook

Trigger: `alert_type=stale_ingest`.

Primary diagnosis without shell:

- `/console/status` -> **Sync Freshness** shows stale days and completeness.
- `/console/status` -> **Last Sync Outcome** shows whether the previous run failed by source.
- `/console/history?command=sync` shows the latest accepted/rejected manual sync commands with request/job correlation.
- `/console/logs?lines=200` shows the last `Sync summary` and any `ALERT` event.

Response:

- If `Last Sync Outcome` is missing, check whether cron/service health is also failing in **Health Checks**.
- If one source failed, treat it as a provider-specific incident first.
- If all sources are old, run one manual sync from `/console/operations`.
- For `P1`, pause trust in daily coaching output until the console shows fresh data.

### 9.4 Auth expiry playbook

Trigger: `alert_type=auth_expiry`.

Primary diagnosis without shell:

- `/console/status` -> failed provider detail usually names `token expired`, `unauthorized`, `invalid_grant`, or missing credentials.
- `GET /api/v1/status?timeout=5` gives the same provider check details for machine clients.
- `/console/logs?lines=200` shows the alert and the dependency check failure.

Response:

- Withings: complete the Withings browser auth flow documented in `docs/operator_guide.md`, then verify with `/console/status`.
- Dropbox recovery uses [verified replacement by connection or backup destination](dropbox_qualification.md#recovery). Restore the reviewed identities first. Keep scheduled jobs stopped until verification succeeds.
- JEFIT reads require a valid grant, proof and settled ledger. See [training operations](jefit_read_operator.md).
- Do not repeatedly run sync while auth remains expired; it will only extend the failure streak.

### 9.5 Repeated failure playbook

Trigger: `alert_type=repeated_failures`.

Primary diagnosis without shell:

- `/console/history` -> filter by the alert `job_id`, request ID, command, or `outcome=failed`.
- `/console/logs?lines=200` -> filter by the alert `job_id` or operation name.
- `/console/status` -> compare health checks and last sync source failures.
- `/console/operations` -> confirm whether a command is currently rate-limited or blocked by the high-risk operation guard.

Response:

- If the failures are sync failures with a single failed source, follow the provider-specific stale/auth playbook.
- If failures are timeouts, check whether the operation eventually completed in logs before retrying.
- Never retry a retired programming command. For message failures, reconcile the delivery journal and destination first. Never repeat an uncertain send.


## Remote maintenance from a phone

Sign in as an owner and open [Maintenance](/console/maintenance). Choose **Run report**
for backup storage, JEFIT activation or Apple Health coverage. Reopen a result
from Maintenance or Jobs if the connection drops. Apple coverage counts the last
50 complete local days. The JEFIT report checks stored activation evidence and
does not contact the provider, issue a grant or change the history boundary.

Ship new reports through the normal tested main deployment. Register each fixed
callable in `PACKAGES` in `pete_e/infrastructure/maintenance.py`. Use the read-only
query helper and return bounded, credential-free summaries. The owner POST
`/console/maintenance/run` accepts only an installed package key with session
and CSRF checks. There is no code upload or shell command input.

Use **Backup and storage** to see the historical job result and timestamp. Verify current identity independently with `python -m scripts.dropbox_destination check` under the service environment.
A failed encrypted upload during deployment triggers a Telegram warning before
migration. The new local backup is retained and deployment proceeds without
a confirmed off-site copy. Restore Dropbox capacity and confirm a subsequent
upload completes. Earlier failed uploads are not retried automatically.
Scheduled backups continue to return a failure on upload errors. Monitor local
disk usage and Dropbox quota. Only reviewed Dropbox backups and subsequent
verified uploads are eligible for [automatic rotation](#dropbox-rotation).

If local backup or encryption fails, the tracked deploy script sends a short SHA, exit code,
error category and storage information through the existing Telegram sender.
Migration and restart stop there. The updated page requires a successful
installation and restart. Raw backup output stays in the local deployment log.
An unconfirmed readiness result means the local probe did not verify the API.
Even a successful probe does not verify external access or provider sync.

### Compare Wi-Fi and mobile navigation

In full owner view open **Account → Maintenance → [Network Diagnostics](/console/maintenance/network)**.
Stay in the same tab or Home Screen app throughout.

1. On home Wi-Fi, tap **Test Wi-Fi** and wait for completion. Leave the app in the foreground.
2. Tap **Time Wi-Fi**. Open Food and Trends from the menu, letting each load, then tap **Finish** at the top.
3. Turn Wi-Fi off, wait for 5G, and repeat with **Test 5G** and **Time 5G**. The buttons label the current connection manually.
4. Use **Copy results** to share timings or **Clear results** to discard them. For a second comparison reverse the order to check for warm caches.

Each test uses five sequential tiny requests and one 256 KiB download to Pete.
The owner session, CSRF and shared rate limiter apply (30 samples per minute per
client and account). Each request has an eight-second deadline. Two failures,
an access or rate-limit error, or an invalid response stop the run early.
The download figure includes request latency. Reused connections and browser
privacy settings can leave DNS, TCP, TLS or server timings unavailable.

Compare median first byte with Pete time (application work through headers,
including authentication and any rate-limit checks). A large Wi-Fi-only gap
with similar app time points towards the connection or proxy path. It cannot
establish NAT loopback. Compare on another Wi-Fi network before changing DNS.
A slow Pete time for the same page on both networks suggests investigating
that page's server work. Page load includes initial assets and can exclude
later updates such as Today’s dashboard refresh.

Timing real pages is opt-in for five minutes or until returning to diagnostics.
The last 12 primary navigation attempts and latest test per label are kept in tab storage
scoped to the owner login, expiring after 30 minutes of inactivity. The app
keeps up to six section requests per Trends visit. It records no URLs, cookies,
readings or page content in results. Normal request logs and
rate-limit records still apply. No special server setup or AI calls are needed.

### Investigate slow Trends reads

Use **Time Wi-Fi** or **Time 5G**, visit Trends, let both sections load, then
select **3 months**. Open Food, revisit Trends and tap **Finish**. Use **Copy
results**. Keep the connection unchanged for this comparison. If a page stalls,
tap another tab in Pete's menu and finish there.

- **Shell** measures the initial Trends page. **Tap to load** starts at the
  menu tap. **Document download** spans first to last response byte.
- Chart and summary load independently. **Headers** starts at the section
  request. **Download** runs from headers through reading the body. KiB shows
  decoded body size. **Draw** measures synchronous canvas work, excluding
  subsequent screen paint. **From tap** includes any time spent choosing a
  longer range after arriving.
- **Cancelled** can mean a different range superseded a request. **Abandoned**
  means a page or section was still outstanding when leaving or ending the
  recording. This is a browser observation. Pete may still have returned 200.
  Closing the tab or terminating the app can lose the timing. Each section
  times out after 15 seconds and can be retried independently.

Login and Today warm the 28-day chart. Seven days uses the same data. The
browser requests 90, 180 or 365 days on demand and reuses loaded history while
the page stays open. Custom dates use the smallest window covering the start.
The server caches health rows by profile and date range. The full report at
`/console/trends?view=full` remains available as a fallback.

| Chart cache | Meaning |
| --- | --- |
| Full window | Loaded the requested chart window. Expect this for a new range, after a restart, a date or profile change, eviction or 30 minutes. |
| Hit | Reused cached health rows. The age shown is time since the last full read. |
| Last 7 days | Replaced the latest seven days. The query includes six earlier days for rolling calculations. |
| Shared read | Waited for an existing load. The Wait time belongs to this request. |
| Bypassed | This request did not use the browser cache. Check whether history is available. |

The application records a `trends_reads` event for each chart, summary, full report or warmup with
the cache outcome, failed read names and durations. Only full owners receive
the timing details in Trends HTML. Diagnostics copies known labels and timings.
Chart and coach state times include their own nested reads.
Health includes obtaining a connection and processing results. **Health SQL**
measures executing and fetching that health query through the database driver.
Strength, workouts and plan measure the respective reader calls, which can span
multiple statements. An unavailable optional source can still have a duration.
Avoid adding nested times to the totals. Some time in Pete also covers
authentication, chart preparation and HTML rendering.

For the coaching query, compare **Summary → From tap**, **Coach state** and
its **Health SQL** over several visits on one connection. Use the 28-day
chart each time. A chart cache hit still runs a fresh 35-day coaching read.
The daily values reuse today's row during that request, so expect one
`coach_sql` and no separate `daily_sql`. Check that readiness, reliability,
last data date and averages agree with the current observations. The same
summary reader serves Today. No extra server configuration is required.

## Direct Apple Health delivery

Open [Apple Health uploads](/console/maintenance/apple) as an owner. Choose
the intended profile. Issue a separate token for Health Metrics and Workouts.
Each issuance immediately replaces the old token. Paste the entire value
(including Bearer) into the matching automation’s Authorization header.
Never include the token in a URL, screenshot, support message or log.

Both automations send uncompressed JSON v2 via HTTPS POST to
`/api/v1/health/ingest` with `Content-Type: application/json`. Select the
[Default date range](https://help.healthyapps.dev/en/health-auto-export/automations/rest-api/)
for both hourly automations. This includes yesterday and today so morning
reports can see last night's sleep. Previous 7 Days excludes today.
Use Manual Upload for older gaps. Test with the phone unlocked. For Health Metrics use daily summaries. For Workouts
include workout metrics grouped by minute and leave routes off. Start with
batching off. Run each once manually, then refresh the page and check
accepted times, counts, skipped rows and latest recorded days. Enable both
automations. Only after both show current, type `DIRECT` under Switch daily
sync to direct uploads and submit. Disable the old phone Dropbox exports
after that. Keep historical files. The switch affects scheduled imports for
that profile. It does not change manual Dropbox import or database backups.
To roll back, resume the old exports and choose Resume scheduled Dropbox
imports. Revoke the two tokens separately to stop direct delivery.

For direct delivery, **System Status → Apple Health API** reads the same
local feed states as the uploads page. Both feeds must be current when
switching to direct uploads. After setup a quiet, previously verified
Workouts feed can coexist with a healthy API check. A new or replaced
token still needs its own successful delivery. The existing Dropbox probe
runs only when the active profile
bound to that legacy check still uses scheduled Dropbox imports. A
database error does not trigger a fallback probe. Allow the existing
status cache to expire after a change.

**Account → Connections** shows JEFIT sync time and, for owners, the
selected profile’s Apple receipts and latest Withings measurement. A
reading today is independent of a successful job. An empty daily Withings
row does not count. The optional Withings sync line requires an explicit
outcome on a matching profile job. A global log entry or successful
reachability check cannot establish when that profile last synced.

The endpoint accepts the Health Auto Export data.metrics or data.workouts
array for the token. A successful reply reports the feed, duplicate flag,
record count and skipped rows. The receipt and upserts commit together.
Identical payloads are acknowledged without applying them again. New payloads
update matching metrics and workout samples. Omitted records are never
deleted. Apple workout samples remain separate from JEFIT strength history.
Daily summaries and derived scores refresh on the existing sync schedule.

* 401 indicates an invalid or replaced token. 415 requires uncompressed JSON.
  For 422 check the matching automation and JSON version. A partial import
  needs review before switching. A 503 indicates a write or service failure.
* The application caps each upload at 8 MiB. The example proxy defaults to
  1 MiB. To match the application limit, copy the existing proxy location
  inside the HTTPS server, change the copy to an exact match
  `location = /api/v1/health/ingest` and add `client_max_body_size 8m;`
  inside that copy. Retain all forwarding, timeout and rate controls.
  Back up the original, test with `nginx -t` and reload nginx. Check nginx
  errors for rejected sizes. For larger exports shorten the date range or
  split batches. A 413 at nginx never reaches Pete. Identical replays can
  refresh the receipt timestamp without advancing the observation day.
  Use daily summaries for Health Metrics including sleep, and minute-level
  samples for Workouts.
* The 15-minute monitor sends a P2 to Telegram after 24 hours without
  Health Metrics. When both feeds are silent for that profile, one alert
  names both. Metrics older than two local days still warrant investigation.
  Explicit failures recorded by Pete, partial imports and disabled direct
  feeds still alert. Repeated warnings are suppressed for 12 hours per feed.
* Workouts silence alone never sends a Telegram alert. Health Auto Export
  can skip a send when there is no new data. After 24 hours without an
  accepted upload, a verified feed shows **No recent workouts received**.
  After 168 hours, System Status shows an advisory. If you expected new
  workouts, check the phone automation and its activity log. A successful
  empty or duplicate export resets the delivery clock. The clock measures
  receipt time, not the date of the last workout. Coaching continues to
  check the age of the evidence independently.

### Dropbox rotation

1. Sign in as owner and open Maintenance → Dropbox retention. Check the backup
   and storage status. The service and backup scripts must share the same
   private BACKUP_ROOT, Dropbox app, backup directory and encryption key.
   Before switching releases stop older backup and retention workers. Set
   DROPBOX_RETENTION_AUTHORITY_DIR to the same private, service-owned 0700
   directory for every writer. Keep it on persistent storage outside backups
   and exclude it from restore jobs. See [retention v3](dropbox_qualification.md#retention-v3)
   for the required new approval and rollback procedure.
   Complete [owner enrollment and reconciliation](dropbox_qualification.md#rollout)
   before enabling uploads or previewing. All four scopes including
   account_info.read are required. The quota warning threshold is 85%.
   Keep a separate secure copy of the encryption key.
2. Select **Preview Dropbox cleanup**. Inspect the exact files, estimated
   savings and retained sets. The defaults protect the newest complete set,
   five recent deployment or unclassified legacy sets and the newest available
   set per UTC calendar day, Monday-based week and month over 7 days, 4 weeks
   and 3 months including the current periods. These can overlap. Missing
   periods have no substitutes. Unrelated files, incomplete sets, empty folders
   and latest are left alone. The preview does not change an active policy.
3. Only after reviewing, enter **PRUNE AND ENABLE** and approve within 30
   minutes. Pete rechecks the inventory and verifies the newest retained
   encrypted set against Dropbox hashes, decrypts it and checks the PostgreSQL
   catalog. This works even when Dropbox is full. It does not replace a
   regular restore drill. File deletions require matching revisions. A partial
   failure may leave incomplete sets. Review again after any failure.
4. Enter **BACK UP NOW** and run a backup. Check the job, upload status and
   activity. If Dropbox remains full, inspect unrecognised files and other
   account usage separately. A failed upload never triggers pruning. Use a
   complete timestamped set for disaster recovery because an interruption
   during latest refresh can leave mixed copies.
5. Approval enables Monday–Saturday backups at 02:30 server time alongside
   Sunday and deployment backups. Rotation follows successful verified uploads.
   **PAUSE PRUNING** stops rotation and the extra daily runs. Renew approval
   to change settings or enrol additional files. Private local state in
   BACKUP_ROOT/.retention.json tracks reviewed fingerprints and recent activity.
   A matching current receipt outside the backup tree is also required.
   Never restore a receipt. Missing or stale records and interrupted pruning
   disable rotation and extra daily backups pending new approval. Sunday and
   deployment backups remain available. Check retained files and partial sets
   before approval. Local backups and encrypted staging accumulate independently.
