# API Endpoint Inventory

Last audited: 2026-09-04.

Versioning note: each path below is also mounted under `/api/v1` as the preferred API surface. For example, `/metrics_overview` is available as `/api/v1/metrics_overview`. Unversioned routes remain temporarily for backward compatibility and are deprecated from 2026-05-15; see `docs/api_v1_migration_note.md`.

Classification definitions:

- **Read:** returns data or status without mutating application state.
- **Command:** mutates user/application state or starts an operator workflow.
- **Admin:** operational or deploy surface that should remain restricted to trusted operators/automation.

| Method | Path | Classification | Auth | Source | Notes |
| --- | --- | --- | --- | --- | --- |
| GET | `/` | Read | None | `pete_e/api_routes/root.py` | Root health/banner response. |
| POST | `/` | Read | None | `pete_e/api_routes/root.py` | Backward-compatible no-op root response; does not mutate state. |
| GET | `/metrics_overview?date=YYYY-MM-DD&profile=slug` | Read | Machine `X-API-Key` or browser session | `pete_e/api_routes/metrics.py` | Profile-authorized health metrics plus intentionally global Big Four strength rows. |
| GET | `/daily_summary?date=YYYY-MM-DD&profile=slug` | Read | Machine `X-API-Key` or browser session | `pete_e/api_routes/metrics.py` | Profile-authorized health plus intentionally global training/strength facts. |
| GET | `/recent_workouts?days=N&end_date=YYYY-MM-DD` | Read | Machine `X-API-Key` or browser session | `pete_e/api_routes/metrics.py` | Recent workout history. |
| GET | `/coach_state?date=YYYY-MM-DD&profile=slug` | Read | Machine `X-API-Key` or browser session | `pete_e/api_routes/metrics.py` | Coach context with profile-scoped health and nutrition trends plus intentionally global workout/strength facts. Owners and the trusted machine key may read any active profile; other browser users are assignment-scoped. |
| GET | `/goal_state?profile=slug` | Read | Machine `X-API-Key` or browser session | `pete_e/api_routes/metrics.py` | Current goal metadata. Omitted profile selection is principal-aware; missing and unassigned profiles share the same 404 contract. |
| GET | `/user_notes?days=N` | Read | Machine `X-API-Key` or browser session | `pete_e/api_routes/metrics.py` | Recent user notes. |
| GET | `/plan_context?date=YYYY-MM-DD&profile=slug` | Read | Machine `X-API-Key` or browser session | `pete_e/api_routes/metrics.py` | Authorized profile plan context with profile-over-legacy fallback. |
| GET | `/sse` | Read | Machine `X-API-Key` or browser session | `pete_e/api_routes/metrics.py` | Server-sent heartbeat stream. |
| GET | `/nutrition/access` | Read | Nutrition bearer on versioned path only | `pete_e/api_routes/nutrition.py` | Check current write permission and management mode without meal data. |
| GET | `/nutrition/log-macros` | Read | Machine key, browser session or restricted bearer | `pete_e/api_routes/nutrition.py` | Read by exactly one of `log_id` or `client_event_id`. Returns a revision for corrections. |
| GET | `/nutrition/daily-summary?date=YYYY-MM-DD&profile=slug` | Read | Machine `X-API-Key` or browser session | `pete_e/api_routes/nutrition.py` | Aggregate only the resolved owner’s rows. |
| POST | `/nutrition/log-macros?profile=slug` | Command | Machine `X-API-Key` or `operator`/`owner` browser session | `pete_e/api_routes/nutrition.py` | Creates a log owned by the authorized persisted profile, or null-owned in settings-only mode. |
| PATCH | `/nutrition/log-macros/{log_id}?profile=slug` | Command | Machine `X-API-Key` or `operator`/`owner` browser session | `pete_e/api_routes/nutrition.py` | Ownership-filtered explicit-ID update. Missing and unauthorized IDs share `404 nutrition_log_not_found`. |
| GET | `/plan_for_day?date=YYYY-MM-DD&profile=slug` | Read | Machine `X-API-Key` or browser session | `pete_e/api_routes/plan.py` | Planned workout rows from the authorized profile/effective plan. |
| GET | `/plan_for_week?start_date=YYYY-MM-DD&profile=slug` | Read | Machine `X-API-Key` or browser session | `pete_e/api_routes/plan.py` | Planned week rows from the authorized profile/effective plan. |
| GET | `/plan_decision_trace?plan_id=N&week_number=N&profile=slug` | Read | Machine `X-API-Key` or browser session | `pete_e/api_routes/plan.py` | Planner decision trace after resolving the optional/default profile and authorizing the persisted plan owner. Missing and wrong-profile plan IDs share `404 plan_not_found`. |
| POST | `/run_pete_plan_async?weeks=4&start_date=YYYY-MM-DD` | Command | Machine `X-API-Key` or `operator`/`owner` browser session | `pete_e/api_routes/plan.py` | Queues a durable `plan` job that starts `pete plan`; `weeks` defaults to the only supported value, `4`, and other values are rejected before job creation. Guarded as high-risk until the spawned process exits. |
| GET | `/healthz` | Read | None | `pete_e/api_routes/status_sync.py` | Liveness probe; confirms the API process can serve requests without running dependency checks. |
| GET | `/readyz?timeout=N` | Read | None | `pete_e/api_routes/status_sync.py` | Public readiness probe; checks only PostgreSQL connectivity and authoritative schema compatibility, returns only coarse status, never calls providers, and returns `503` on failure. |
| GET | `/metrics` | Admin | Machine `X-API-Key` or browser session | `pete_e/api_routes/status_sync.py` | Prometheus text metrics for guarded jobs, retries, failures, and dependency health. |
| GET | `/status?timeout=N` | Admin | Machine `X-API-Key` or `operator`/`owner` browser session | `pete_e/api_routes/status_sync.py` | Runs parallel operational provider checks behind a TTL cache and shared PostgreSQL limit. |
| POST | `/sync?days=N&retries=N` | Command | Machine `X-API-Key` or `operator`/`owner` browser session | `pete_e/api_routes/status_sync.py` | Runs sync as a durable `sync` job; guarded as high-risk until the sync worker finishes. |
| GET | `/logs?lines=N` | Admin | Machine `X-API-Key` or browser session | `pete_e/api_routes/logs_webhooks.py` | Returns recent application log lines. |
| POST | `/webhook` | Admin | GitHub HMAC plus event/repository/ref/delivery validation | `pete_e/api_routes/logs_webhooks.py` | Size-bounds and validates a signed main push, uniquely claims the GitHub delivery, and queues the validated exact SHA; guarded as high-risk until deployment exits. |

Protected machine routes reject `api_key` query parameters. Send the machine key only in the `X-API-Key` header so secrets do not leak into browser history, logs, or referrers. Browser-only auth/session routes do not accept the machine API key.

Browser sessions are role checked. Read routes allow any authenticated user. Command routes require an `operator` or `owner` session and valid CSRF token for browser requests.

Profile-sensitive read routes additionally retain an explicit authenticated
principal through the application service. `owner` sessions have global profile
read access; `operator` and `read_only` sessions require an
`auth_user_profiles` assignment. The configured machine API key has explicit
trusted `profiles:read:any` scope. Existing-but-unassigned and missing profile
slugs both return `404 profile_not_found` with the message `Profile not found.`.

An explicit plan ID is only a locator, not authorization. The decision-trace
route checks `training_plans.profile_id` after profile resolution. Profile-owned
active and historical plans are readable only by that profile. A null-owned plan
is readable through a profile-facing request only while it is that profile's
current effective legacy fallback; settings-only identity is likewise limited
to the sole active legacy plan. Missing and unauthorized plan IDs both return
`404 plan_not_found` with the message `Plan not found.`.

Nutrition ownership follows the same profile-selection policy. The persisted
`nutrition_log.profile_id` is authoritative, and a request body, source label,
context string, or known `log_id` cannot establish or change ownership. Persisted profiles use only their own rows.
Settings-only access uses only null-owned rows. Missing and wrong-profile
explicit IDs both return `404 nutrition_log_not_found` with the message
`Nutrition log not found.`. Public nutrition responses do not include
`profile_id`.

A browser pairing starts with read access for one explicitly selected profile.
The granting owner and profile must remain active. The same owner can opt in
to logging and corrections. The Site reads the current permission revision from
`GET /api/v1/nutrition/access` and includes it in `X-Nutrition-Revision` on
browser-paired writes. A change of permission invalidates prior revisions.
Server configuration takes precedence.

All five versioned nutrition operations also accept the optional server-managed
[private ChatGPT bearer](../integrations/chatgpt/README.md). It is bound to
one configured active profile. It rejects profile selection, requires an event
ID and offset timestamp on creation, and requires a quoted revision in
`If-Match` on edits. Writes are disabled by default.

## Browser Console Command Routes

The server-rendered operator console is mounted outside `/api/v1`. These routes are browser-session only and do not accept the machine API key.

| Method | Path | Classification | Auth | Source | Notes |
| --- | --- | --- | --- | --- | --- |
| GET | `/console/maintenance/nutrition` | Read | Owner browser session | `pete_e/api_routes/web.py` | List active profiles and current pairing permissions. |
| POST | `/console/maintenance/nutrition/manage` | Command | Owner browser session + CSRF | `pete_e/api_routes/web.py` | Pair read-only, enable writes, return to read-only or revoke the current pairing. |
| GET | `/console/nutrition` | Read | Any authenticated browser session with an assigned/default profile | `pete_e/api_routes/web.py` | Renders only the principal-aware default profile's nutrition scope. |
| POST | `/console/nutrition/logs` | Command | `operator`/`owner` browser session + CSRF | `pete_e/api_routes/web.py` | Creates a nutrition row for the principal-aware default profile. |
| POST | `/console/nutrition/logs/{log_id}` | Command | `operator`/`owner` browser session + CSRF | `pete_e/api_routes/web.py` | Updates only an explicitly authorized nutrition log; a known ID grants no access. |
| GET | `/console/logs?lines=N&tag=TAG&outcome=OUTCOME` | Read | Any authenticated browser session | `pete_e/api_routes/web.py` | Renders recent application logs with request/job columns and basic filters. |
| GET | `/console/jobs` | Read | `operator`/`owner` browser session | `pete_e/api_routes/web.py` | Renders current and recent durable command jobs. |
| GET | `/console/jobs/{job_id}` | Read | `operator`/`owner` browser session | `pete_e/api_routes/web.py` | Renders one job with captured stdout/stderr summaries when present. |
| GET | `/console/jobs/{job_id}/status` | Read | `operator`/`owner` browser session | `pete_e/api_routes/web.py` | Returns one job status as JSON for polling. |
| GET | `/console/history?q=TEXT&command=NAME&outcome=OUTCOME&limit=N` | Read | `operator`/`owner` browser session | `pete_e/api_routes/web.py` | Renders searchable durable command audit history with request/job/user/auth correlation. |
| GET | `/console/history.json?q=TEXT&command=NAME&outcome=OUTCOME&limit=N` | Read | `operator`/`owner` browser session | `pete_e/api_routes/web.py` | Returns recent command audit history as JSON for console polling or diagnostics. |
| GET | `/console/operations` | Read | `operator`/`owner` browser session | `pete_e/api_routes/web.py` | Renders command controls with typed confirmation phrases. |
| POST | `/console/operations/run-sync` | Command | `operator`/`owner` browser session + CSRF + typed confirmation | `pete_e/api_routes/web.py` | Creates a durable `sync` job through the high-risk operation guard. Confirmation phrase: `RUN SYNC`. |
| POST | `/console/operations/generate-plan` | Command | `operator`/`owner` browser session + CSRF + typed confirmation | `pete_e/api_routes/web.py` | Creates a durable `plan` job that starts `pete plan`. The fixed, read-only duration is 4 weeks; unsupported submitted values are rejected before job creation. Confirmation phrase: `GENERATE PLAN`. |
| POST | `/console/operations/run-sunday-review` | Command | `operator`/`owner` browser session + CSRF + typed confirmation | `pete_e/api_routes/web.py` | Creates a durable `sunday_review` job that starts `python -m scripts.run_sunday_review`. Confirmation phrase: `RUN SUNDAY REVIEW`. |
| POST | `/console/operations/lets-begin` | Command | `operator`/`owner` browser session + CSRF + typed confirmation + start-date confirmation | `pete_e/api_routes/web.py` | Creates a durable `lets_begin` job that starts `pete lets-begin --start-date YYYY-MM-DD`. Requires the `start_date` field and an exact matching `start_date_confirmation`. Confirmation phrase: `BEGIN STRENGTH TEST`. |
| POST | `/console/operations/preview-message` | Command | `operator`/`owner` browser session + CSRF | `pete_e/api_routes/web.py` | Queues an application callback that builds and stores one `summary`, `trainer`, or `plan` preview without sending it. |
| POST | `/console/operations/resend-message` | Command | `operator`/`owner` browser session + CSRF + typed confirmation | `pete_e/api_routes/web.py` | Creates a durable `message_resend` job that starts `pete message --<type> --send`. Confirmation phrase: `RESEND MESSAGE`. |
| POST | `/console/operations/morning-report-preview` | Command | `operator`/`owner` browser session + CSRF | `pete_e/api_routes/web.py` | Builds a morning report through a synchronous durable callback job without sending it; accepts an optional `target_date` in `YYYY-MM-DD` form. |
| POST | `/console/operations/morning-report-send` | Command | `operator`/`owner` browser session + CSRF + typed confirmation | `pete_e/api_routes/web.py` | Builds and conditionally sends a non-blank morning report through a synchronous durable callback job. Confirmation phrase: `SEND MORNING REPORT`. |

## Error and Correlation Contract

All API errors use a common envelope:

```json
{
  "error": {
    "code": "unauthorized",
    "message": "Invalid or missing API key",
    "correlation_id": "7f0f4a10-2e67-4b5a-94a9-9e8f27dbcf5d"
  }
}
```

When useful, `error.details` contains machine-readable context such as the active guarded operation or validation errors.

Clients may send either `X-Correlation-ID` or `X-Request-ID`. If neither is present, the API generates a UUID. Responses include both `X-Correlation-ID` and `X-Request-ID` with the resolved value so UI clients and logs can tie a failed request to operator-visible diagnostics.

## High-Risk Operation Guard

[Command identity and recovery](profile_command_contracts.md) apply to both
HTTP mounts of sync and asynchronous planning and to the profile operations
in the console. Pass `?profile=slug` and a UUID `Idempotency-Key`, or use JSON
`profile` and `request_key` in the console. The response carries
`X-Command-Target-ID` after selection. Job lists, detail and polling require
current authority for each target. Legacy jobs and global command history
require global read authority.

Database-backed operation locks exclude overlapping work for one profile.
Independent profiles can run concurrently. Deployments conflict with all
profiles. Overlap and already-completed exact requests return 409. Job worker
and ownership tokens fence progress, heartbeats and terminal writes.
Callbacks and child processes hold transaction barriers across execution.
Deployment still hands off to an independent systemd unit.

## Command Protections

Deep status and state-changing command routes use PostgreSQL-backed atomic
fixed-window throttling shared by every worker and retained across API restarts.
Dimensions include client identity, authenticated user/machine identity, and a
broader per-operation bucket. Defaults are:

- `PETEEEBOT_COMMAND_RATE_LIMIT_MAX_REQUESTS=10`
- `PETEEEBOT_COMMAND_RATE_LIMIT_WINDOW_SECONDS=60`
- `PETEEEBOT_COMMAND_RATE_LIMIT_GLOBAL_MULTIPLIER=5`

When exceeded, the API returns `429` with `error.code=rate_limited` and a `Retry-After` header.

High-risk commands also have execution time bounds:

- `POST /sync`: default `timeout=300` seconds, accepted query range `1..900`.
- `POST /run_pete_plan_async`: default subprocess timeout `900` seconds, accepted query range `30..3600`.
- `POST /webhook`: uses `PETEEEBOT_PROCESS_TIMEOUT_SECONDS` for the deploy subprocess.

If synchronous command execution exceeds its timeout, the API returns `504` with `error.code=command_timeout` and the durable `job_id`. The underlying guarded operation remains protected until its worker actually finishes, so a timed-out sync cannot immediately overlap with plan, message resend, or deploy.

## Command Audit Logging

Operator command handlers persist the same audit fields to `web_console_command_history` and also emit `CHECKPOINT` log entries with tag `AUDIT` and checkpoint `operator_command`. Events include the command name, outcome, correlation ID, authenticated user where available, auth scheme, client identity, and a redacted summary. Browser console handlers audit `authorization_denied`, `confirmation_failed`, `started`, `succeeded`, and `failed` outcomes. Existing API-triggered sync, plan, and deploy commands also audit start/success/failure outcomes.
