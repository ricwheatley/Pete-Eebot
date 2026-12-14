# Pete Eebot Operator Guide

This guide is for the person running Pete Eebot as an operator, not just as a developer. It covers:

- first-time setup
- routine daily and weekly operations
- the command surfaces you will actually use
- how the training plan engine is wired
- how to change weekly workout parameters under the unified globally aware planner, including Blaze, runs, assistance work, core work, and main lifts
- when to make a database change vs a code change

Pete Eebot is a Python application with Postgres as its source of truth. The practical control surfaces are:

- the `pete` CLI
- the Postgres database
- the Telegram listener
- the optional FastAPI service

Supported deployment profile today: run the application natively from `/opt/myapp/shared/venv` on Ubuntu, with Postgres reachable from the host. Docker Compose is supported only for Postgres; there is no supported Pete-Eebot application container image.

## 1. Mental Model

The important operating concepts are:

- `training_plans`: one row per generated plan block; managed rows carry the
  owning `profile_id`, while null identifies legacy compatibility
- `training_plan_weeks`: one row per week within a plan
- `training_plan_workouts`: scheduled sessions with canonical baseline and effective/exported prescriptions
- `plan_readiness_adjustments`: readiness decision/audit ledger for each plan week
- `training_max`: persisted profiles use only revision-verified owned maxima
- `profile_running_goals`: at most one complete transitional running-goal row
  per stable coached-person profile ID. Missing command goals are unavailable
- `exercise_programming_metadata`: Pete-owned programming metadata used to choose assistance and core exercises
- `wger_exercise`: the local exercise catalogue used for IDs, names, categories, and export
- `wger_export_log`: retained legacy history. Use the owned export journal for recovery
- `nutrition_log`: approximate macro events with nullable persisted profile ownership; Postgres is the source of truth

Current plan generation behaviour

- Read the [command contract](profile_command_contracts.md) before scheduling
  personal jobs. Use `pete --profile-id ID plan` for a four-week block and
  `pete --profile-id ID lets-begin` for a managed assessment. Both need
  eligible owned maxima. There is no onboarding exemption or owned target repair.
- Commands assemble the retained profile's owned observations and running goal.
  Missing goals are unavailable. See [plan inputs](plan_generation_context.md),
  [strength evidence](scoped_strength_facts.md) and
  [reported completion](strength_completion_contracts.md).
- Only the previous active plan of this profile can be deactivated. Legacy plans
  remain separate. Managed episodes keep assistance/core assignments across
  Blocks 1-3. A manual plan cannot replace an active managed episode.
- The exercise catalog is shared. Only the attested legacy Wger slot executes.
  Review [export recovery](wger_export_contracts.md) before a retry.

Weekly automation behaviour:

For unified planner internals (context assembly, stress budget, constraint catalog, and decision trace semantics), see `docs/unified_global_planner.md`.

Planner experiments are gated by feature flags. See `docs/planner_feature_flags.md` for safe defaults, override syntax, audit-log checks, and rollback steps.

- the Sunday review path resolves the managed episode/profile before validation
  and calibrates the upcoming week against that exact profile-owned plan;
  legacy review uses only the null-profile plan
- if a managed strength episode is at its rollover point, Pete advances test -> Block 1 -> Block 2 -> Block 3; after Block 3 it completes the episode and starts the next test episode
- otherwise it re-exports the upcoming active week to wger
- the current rollover decision is calendar-based and uses authoritative strength episode stages for managed plans; legacy plans still use active plan dates and length, and `training_cycle`/`training_blocks` are not authoritative
- readiness assessment is non-mutating; application is transactional and derives effective sets/RIR from the stored baseline
- managed Sunday readiness uses the episode profile, and explicit plan export
  readiness uses the persisted plan owner even after the default changes

Follow the [18 inventory, preservation and rollback procedure](compatibility_retirement.md).
Profile plans, previews, replacement and explicit trace reads require exact
ownership. There is no default-to-legacy selection. Settings-only presentation
and trace can see only the sole active null plan. Use the application previews,
never the historical SQL functions. A wrong-owner trace returns the same
`404 plan_not_found` as a missing plan. Owned percentage repair remains blocked
before synchronization. No null plan can export.

Nutrition API and console reads and writes resolve the authenticated principal's
profile. A persisted profile, including the active default, cannot read or edit
null history. Trusted settings-only operation selects only unassigned rows.

An explicit nutrition `log_id` is a locator, not authorization. Both the locked
read and final update carry the ownership predicate. Missing IDs, another
profile's IDs, and unauthorized legacy IDs all produce the same
`404 nutrition_log_not_found` response without revealing ownership. Daily
aggregates count only the selected owner's rows. Public responses omit
`profile_id`.

Scheduled and CLI-driven messaging uses the retained command profile. `pete message --summary`, `pete
morning-report`, daily-sync delivery, morning-report operations, message
preview, and the Telegram `/summary slug` command all reach the authoritative daily
summary builder. A profile job uses its retained profile for every part of
the message, including nutrition, recovery, body age and voice inputs.
Scheduled ingestion requires the exact selected sources and their owner.
Health, nutrition and running rows with no owner are excluded from profile
jobs. Missing authority stops the job. Optional unavailable data cannot be
replaced with global history.

The same policy applies outside commands. Health fields and race goals
remain missing when the athlete has no value. Review [goal migration](profile_running_goal_migration.md)
before generating new blocks. Legacy data never fills gaps.

The health natural keys are date for `withings_daily`, Withings group ID for
`withings_measure_groups`, metric/device/timestamp for Apple `DailyMetric`, and
device/date for Apple heart-rate and sleep summaries. Separate partial unique
indexes make ingestion idempotent within each ownership lane while allowing an
owned row and a legacy row to coexist. Distinct authorized observations retain
their prior aggregate semantics; identical natural keys are counted once within that owner.

If profile resolution or a profile-aware nutrition or optional health query
fails, the affected optional content is omitted under the existing resilience
contract and a warning is logged. The builder never falls back to an
unrestricted nutrition or health aggregate. Required sync, plan, and
message-building failures retain their existing behavior.

Health/recovery inputs used by plan generation, readiness, calibration, and
morning adjustments follow the same scope. A managed plan/episode owner is
authoritative; otherwise the effective default is resolved once. Null-owned
legacy plans remain settings-only. A profile-scoped health failure never falls
back to a global summary: optional decisions use their existing insufficient-
data behavior and required managed decisions fail under the existing contract.

Structured planning runs use exact `Workout.profile_id` on every route.
Settings-only readers receive only unassigned runs. Apple
`workout_id` is the provider natural identity and primary key. Exact identity
collisions resolve to the existing row without reassignment; distinct UUIDs on
the same date remain distinct, regardless of matching distance or activity
name.

Plan generation, strength-test generation, managed episode rollover, Sunday
rollover, CLI `plan`/`lets-begin`, API/browser plan jobs, scheduled weekly
automation, morning training guidance, and coach-state run-load reporting use
the scoped running boundary after resolving their authoritative profile. An
episode or persisted plan owner wins over a newly changed default. Scoped
running failure uses empty/insufficient history and never falls back to the
unrestricted workout query.

The standalone `GET /recent_workouts` report requires profile authority.
Only eligible scoped strength facts can be reported. Unknown load and empty
repetitions are distinct from measured zero. The offline `scripts/run_ready.sql`
diagnostic remains an installation tool.

The mixed `daily_summary` and `body_age_daily` tables and their refresh routines
remain trusted legacy analytics surfaces because they combine those global
facts. Profile-facing health instead derives directly from authorized source
rows and computes body age from that scoped history; it never wraps or reads a
globally mixed derived row.

The mixed health readers have been removed. No-profile nutrition adapters
are restricted to null rows. Keep all warehouse access separate from personal
work. See [18](compatibility_retirement.md) for the inventory and recovery.

## 2. First-Time Setup

### 2.1 Environment

Copy `.env.sample` to `.env` and fill in:

- Telegram: `TELEGRAM_TOKEN`, `TELEGRAM_CHAT_ID`
- Withings: `WITHINGS_CLIENT_ID`, `WITHINGS_CLIENT_SECRET`, `WITHINGS_REDIRECT_URI`, `WITHINGS_REFRESH_TOKEN`
- Dropbox: `DROPBOX_APP_KEY`, `DROPBOX_APP_SECRET`, `DROPBOX_REFRESH_TOKEN`, `DROPBOX_HEALTH_METRICS_DIR`, `DROPBOX_WORKOUTS_DIR`
- wger: `WGER_API_KEY`
- Postgres: either `DATABASE_URL` alone or `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_HOST`, optional `POSTGRES_PORT`, and `POSTGRES_DB`
- API/Webhook if you use them: `PETEEEBOT_API_KEY`, trusted-proxy CIDRs,
  `GITHUB_WEBHOOK_SECRET`, immutable GitHub repository ID, exact deploy ref,
  expected Git remote URL, webhook body bound, and `DEPLOY_SCRIPT_PATH`
- Nutrition logging: `USER_TIMEZONE` controls local-date assignment when GPT macro logs omit a timestamp

Notes:

- `DATABASE_URL` is authoritative when present; otherwise the settings layer builds a percent-encoded URL from the complete `POSTGRES_*` set
- if both database sources are present they must describe the same decoded user, password, effective host, port, and database; partial or conflicting component configuration fails startup
- `DB_HOST_OVERRIDE` is an optional typed replacement for `POSTGRES_HOST` in component mode
- configured credentials are secret-typed and redacted from ordinary settings
  representations, model dumps, logs, and validation errors; only provider and
  authentication boundaries explicitly unwrap them, and operators must never log
  an unwrapped value
- the API now fails closed if `PETEEEBOT_API_KEY` is not set
- the webhook/deployer fail closed if the HMAC secret, immutable repository ID,
  expected remote URL, or deploy script is unset

### 2.2 Python Environment

Windows:

```powershell
uv sync --frozen
```

Ubuntu production:

```bash
python3 -m venv /opt/myapp/shared/venv
/opt/myapp/shared/uv-tool/bin/uv lock --project /opt/myapp/current --check
UV_PROJECT_ENVIRONMENT=/opt/myapp/shared/venv \
  /opt/myapp/shared/uv-tool/bin/uv sync --project /opt/myapp/current \
  --frozen --no-dev --no-editable --reinstall-package pete-e
/opt/myapp/shared/uv-tool/bin/uv pip check --python /opt/myapp/shared/venv/bin/python
```

Provision the required uv 0.12.5 tool environment separately as documented in
`docs/venv_setup.md`. Do not regenerate `uv.lock` on the production host.

### 2.3 Database

For a new database, run the authoritative migration history.

Docker path for local Postgres only:

```bash
docker compose up -d db
```

Schema status, upgrade, and verification:

```bash
pete-schema status
pete-schema upgrade
pete-schema verify
```

The runner uses `DATABASE_URL` or complete `POSTGRES_*` configuration. Never run
individual migration files. Existing installations without a ledger must follow
the verified adoption procedure in `docs/schema_management.md`.

### 2.4 OAuth and Credential Sanity Check

Withings:

```bash
pete withings-auth
pete withings-code  # paste the short-lived code at the hidden prompt
pete refresh-withings
```

Dropbox and Withings local sanity check:

```bash
python -m scripts.check_auth
```

### 2.5 Seed the Exercise Catalogue

The local `wger_exercise` catalogue should exist before you start editing plans by exercise ID.

```bash
python -m scripts.sync_wger_catalog
```

This refreshes the catalogue and seeds:

- `wger_exercise.is_main_lift`
- missing `exercise_programming_metadata` rows with `difficulty = 0`
- first-run default ratings and role flags from `pete_e/domain/schedule_rules.py`

### 2.6 Seed Training Maxes

Pete Eebot uses the latest TM per `lift_code`. The current built-in lift codes are:

- `bench`
- `squat`
- `ohp`
- `deadlift`

Example:

```sql
INSERT INTO training_max (lift_code, tm_kg, source, measured_at)
VALUES
  ('bench', 95.0, 'manual', CURRENT_DATE),
  ('squat', 140.0, 'manual', CURRENT_DATE),
  ('ohp', 62.5, 'manual', CURRENT_DATE),
  ('deadlift', 180.0, 'manual', CURRENT_DATE)
ON CONFLICT DO NOTHING;
```

## 3. Routine Operations

### 3.1 Health Checks

Quick dependency check:

```bash
pete status
```

View recent logs:

```bash
pete logs
pete logs SYNC 100
pete logs PLAN 100
pete logs API 100
pete logs JOB 100
```

Logs are JSON lines in production. Use `docs/logging_observability.md` for the field schema and request/job triage workflow.

Current and recent command jobs are visible in the browser console at `/console/jobs`. Use it after running sync, plan generation, weekly review, strength-test start, message resend, or deploy-triggered workflows to confirm status, requester, auth scheme, timestamps, exit code, and redacted output summaries. Search `/console/history` when you need the durable audit trail for request ID, job ID, user, auth scheme, command, outcome, and safe summary; structured `AUDIT` logs remain a secondary timeline.

### 3.2 Daily Operation

Standard daily ingest:

```bash
pete sync --days 1
```

For deterministic retries use `pete --profile-id ID --request-key UUID sync`.
Keep the emitted target UUID for `pete profile-jobs retry UUID`. Job ownership
and profile authority are checked separately. Same-profile work conflicts with
other active operations for that profile. Deployments exclude all profile jobs.

Sync retries use Tenacity and return a structured failed sync result after exhaustion, including the attempt count, final source statuses, failed sources, run label, and undelivered alerts. The final underlying exception is logged with its traceback for diagnosis; it is not allowed to escape past the sync-result contract.

Withings-only branch:

```bash
pete withings-sync --days 7
```

Apple ingest only:

```bash
pete ingest-apple
```

Apple Health imports use Dropbox `client_modified` timestamps as an exclusive
checkpoint. Files are processed in timestamp order, with Dropbox path as a
deterministic tie-breaker. All files sharing a timestamp form one checkpoint
group: the checkpoint advances past that timestamp only when every discovered
file in the group was handled.

An unreadable download, malformed JSON/ZIP, or parser failure is reported as
`Apple Health=partial` when another file was committed, or
`Apple Health=failed` when none was committed. The result and logs identify the
file path, modification time, stage, and a bounded error reason; health payload
contents are not logged. The checkpoint remains strictly before the earliest
failed timestamp, so the failed file and any later successfully upserted files
are eligible for the next run. Apple metric and workout writes use their
natural conflict keys, so this replay updates or ignores existing rows instead
of duplicating them.

The parser remains best-effort within a structurally valid export: it writes
valid rows and counts invalid rows by section. Any non-zero invalid-row count
marks the file and run as `partial` and holds the same watermark, so correcting
the export can recover the omitted rows without duplicating the valid rows.

To retry, correct or replace the Dropbox export and ensure its
`client_modified` value is later than the last committed checkpoint, then run
`pete ingest-apple` once. Check `/console/jobs`, the command response's
`failure_details` and `alerts`, or logs for the failed path and stage. A
database-write, checkpoint-write, or commit failure rolls back both health data
and checkpoint changes for that run. There is no quarantine table: a file stops
blocking the watermark only after it can be handled successfully. Dropbox
cannot reveal a file that first appears later with a `client_modified` value at
or before an already committed checkpoint; replace such a file so Dropbox gives
it a newer modification time.

Build a morning report:

```bash
pete morning-report
pete morning-report --send
pete morning-report --date 2026-03-31
```

The browser console exposes the same daily workflow under `/console/operations`.
Use **Preview Morning Report** to generate the current report without sending, or
set **Date override** for the same `YYYY-MM-DD` override as
`pete morning-report --date`. Use **Send Morning Report** only after typing
`SEND MORNING REPORT`.
Failures show request and job IDs; use those IDs in `/console/jobs`,
`/console/history`, or `/console/logs` when triaging.

Build and optionally send the daily narrative:

```bash
pete message --summary
pete message --summary --send
pete message --trainer
pete message --trainer --send
```

### 3.3 Weekly Operation

Create and export the next 4-week block:

```bash
pete plan --start-date 2026-04-06
```

Start a new cycle with the strength-test week:

```bash
pete lets-begin --start-date 2026-04-06
```

Important:

- `lets-begin` does not create a full 13-week cycle in one go
- it creates the 13-week strength episode lifecycle and a 1-week strength-test compatibility plan, then exports week 1
- the next Sunday review can then roll that into the following 4-week block

Run the weekly review automation:

```bash
python -m scripts.run_sunday_review --profile-id 41
```

The browser console exposes the weekly/cycle workflows under
`/console/operations`.

- **Run Sunday Review** starts `python -m scripts.run_sunday_review` only after
  an operator types `RUN SUNDAY REVIEW`.
- **Start Strength Test Week** starts `pete lets-begin --start-date
  YYYY-MM-DD` only after an operator enters a `YYYY-MM-DD` start date, types the
  same date again in **Confirm start date**, and types `BEGIN STRENGTH TEST`.

Both commands require a valid CSRF token, an owner or assigned operator,
and an active target profile. Enter its slug. The console creates a durable job
and records command audit history. Independent profiles can run concurrently.
Inspect jobs with current profile access. Global audit history requires an owner.

Build and optionally send the weekly plan message:

```bash
pete message --plan
pete message --plan --send
```

### 3.4 Telegram Operation

The Telegram listener is short-lived. It is designed to be called repeatedly by cron or another scheduler.

```bash
pete telegram --listen-once --limit 5 --timeout 25
```

First [bind a private recipient](profile_command_contracts.md#delivery-and-clocks).
Send `/summary slug`, `/sync slug` or `/lets-begin slug` with the exact profile slug.
The application user must retain command authority. A Telegram chat alone
cannot select or authorize a profile.

### 3.5 Useful Query and Metrics Commands

Ad hoc SQL:

```bash
pete db "SELECT * FROM training_plans ORDER BY id DESC LIMIT 5"
```

Metrics overview:

```bash
pete metrics
pete metrics 2026-03-31
pete metrics 2026-03-24 2026-03-31
```

## 4. Recommended Scheduler Layout

Use the bundled `pete_e/resources/pete_crontab.csv` and remove old
single-default schedules when rolling out. The minute polls enumerate active
profiles using local slots. Reboot sync has its own daily identity. Review
[slot timing and recovery](profile_command_contracts.md#delivery-and-clocks)
before enabling delivery. Avoid running a second independent cron layout.

## 5. How the Plan Generator Works

The key code lives in:

- `pete_e/domain/schedule_rules.py`
- `pete_e/domain/plan_factory.py`
- `pete_e/application/services.py`

Current defaults:

- main-lift days: Monday, Tuesday, Thursday, Friday
- main lifts: bench, squat, OHP, deadlift
- Blaze sessions are added from `BLAZE_TIMES`
- 4-week 5/3/1 blocks are built from `_FIVE_THREE_ONE_TEMPLATE`
- week 4 is the deload week
- two assistance exercises are sampled from the pool for each main lift day
- one core exercise is sampled for each main lift day

For legacy/unassigned plan generation, assistance and core choices remain random samples and are not deterministic:

- assistance mix can change between legacy plan generations

For a Stage-3-managed strength episode, the same candidate and difficulty rules
are used once when the episode starts. The twelve semantic slot assignments are
persisted and remain stable across Blocks 1-3. The next episode samples a new
set. Do not change persisted assignments to react to catalogue edits; an
explicit replacement workflow does not yet exist.
- core movement selection can change between plan generations

If you need deterministic legacy generation in a test, control its randomness. Managed episodes obtain operational reproducibility from persisted assignments after the initial sample.

## 6. Operator Rule: DB Edit or Code Edit?

Use a database edit when:

- you want to change the current active plan only
- you want a one-off change for this week or this block
- you want to add or remove a single workout without changing the generator
- you want to update training max values
- you want to change assistance pool membership without changing scheduling logic

Use a code edit when:

- you want every newly generated plan to change
- you want to change unified run-strength constraints, stress budgeting, or cross-modality scheduling rules
- you want to change Blaze defaults
- you want to change the 5/3/1 percentages, application rest defaults, or assistance schemes
- you want to replace the core main lifts system-wide
- you want recurring runs or cardio sessions to appear automatically

## 7. Inspecting the Current Plan

Find the active plan for one persisted profile (resolve the intended profile ID
first; never choose an active plan only by recency):

```sql
SELECT id, profile_id, start_date, weeks, is_active, created_at
FROM training_plans
WHERE is_active = true
  AND profile_id = <profile_id>;
```

For the legacy compatibility lane, use `profile_id IS NULL` instead. The two
lanes may coexist, so an unqualified `WHERE is_active = true` is ambiguous.

View its weeks:

```sql
SELECT id, plan_id, week_number, is_test
FROM training_plan_weeks
WHERE plan_id = <plan_id>
ORDER BY week_number;
```

View all workouts in a given week:

```sql
SELECT tpw.id,
       tw.week_number,
       tpw.day_of_week,
       tpw.scheduled_time,
       tpw.exercise_id,
       e.name AS exercise_name,
       tpw.baseline_sets,
       tpw.sets,
       tpw.reps,
       tpw.percent_1rm,
       tpw.target_weight_kg,
       tpw.baseline_rir,
       tpw.rir,
       tpw.rir_cue,
       tpw.is_cardio
FROM training_plan_workouts tpw
JOIN training_plan_weeks tw ON tw.id = tpw.week_id
JOIN wger_exercise e ON e.id = tpw.exercise_id
WHERE tw.plan_id = <plan_id>
  AND tw.week_number = <week_number>
ORDER BY tpw.day_of_week, tpw.scheduled_time NULLS LAST, tpw.id;
```

## 8. Adjusting Weekly Workout Parameters

### 8.1 Remove Blaze

There are two distinct cases.

#### Remove Blaze from future generated plans

Edit `pete_e/domain/schedule_rules.py`.

Current behaviour is driven by:

- `BLAZE_ID = 1630`
- `BLAZE_TIMES = { ... }`

Options:

- remove specific weekdays from `BLAZE_TIMES`
- set `BLAZE_TIMES = {}` to remove Blaze entirely

This affects:

- new 4-week 5/3/1 blocks
- new strength-test weeks

After the code change:

1. regenerate the next plan with `pete plan` or `pete lets-begin`
2. if you changed only code and kept the existing active plan, nothing already in the DB will change

#### Remove Blaze from the current active plan only

Delete the corresponding rows from `training_plan_workouts`.

Example for one profile-owned active plan (use `tp.profile_id IS NULL` only when
you deliberately mean the legacy lane):

```sql
DELETE FROM training_plan_workouts tpw
USING training_plan_weeks tw, training_plans tp
WHERE tpw.week_id = tw.id
  AND tw.plan_id = tp.id
  AND tp.is_active = true
  AND tp.profile_id = <profile_id>
  AND tpw.exercise_id = 1630;
```

If you want to remove Blaze from just one week:

```sql
DELETE FROM training_plan_workouts tpw
USING training_plan_weeks tw, training_plans tp
WHERE tpw.week_id = tw.id
  AND tw.plan_id = tp.id
  AND tp.is_active = true
  AND tp.profile_id = <profile_id>
  AND tw.week_number = 2
  AND tpw.exercise_id = 1630;
```

After manual edits to planned workouts, refresh the plan view if you use plan volume analytics:

```sql
REFRESH MATERIALIZED VIEW plan_muscle_volume;
```

### 8.2 Add Runs or Other Cardio

Again, decide whether this is one-off or systematic.

#### Add a run to the current active plan only

1. find a suitable `exercise_id` from `wger_exercise`
2. find the target `week_id`
3. insert a new row into `training_plan_workouts`

Find likely run exercises:

```sql
SELECT id, name
FROM wger_exercise
WHERE name ILIKE '%run%'
   OR name ILIKE '%jog%'
   OR name ILIKE '%treadmill%'
ORDER BY name;
```

Insert the run:

```sql
INSERT INTO training_plan_workouts (
    week_id,
    day_of_week,
    exercise_id,
    sets,
    reps,
    rir,
    percent_1rm,
    target_weight_kg,
    rir_cue,
    scheduled_time,
    is_cardio
)
VALUES (
    <week_id>,
    3,
    <run_exercise_id>,
    1,
    1,
    NULL,
    NULL,
    NULL,
    NULL,
    '18:30:00',
    true
);
```

Notes:

- for cardio rows, `sets=1` and `reps=1` is the existing convention
- duration is not stored in `training_plan_workouts`
- wger comments for cardio are limited compared with the main lift annotations

#### Add recurring runs to every newly generated plan

This is a code change in `pete_e/domain/plan_factory.py`.

The existing factory already inserts Blaze rows before lift rows. The cleanest pattern is to add another scheduling block in:

- `create_531_block_plan`
- and, if needed, `create_strength_test_plan`

Typical operator-safe implementation:

1. add a new constant in `pete_e/domain/schedule_rules.py`, for example `RUN_TIMES`
2. loop over it in `PlanFactory`
3. append cardio rows using the run exercise ID

If you want the run to appear on only some weeks, branch on `week_num`.

### 8.3 Change Assistance Lifts

This is mostly a database job.

Current behaviour:

- WGER sync keeps the catalogue aligned with WGER
- `exercise_programming_metadata` stores Pete-owned ratings and role eligibility
- episode creation samples 2 assistance exercises per lifting day from rows rated `1` through the current adaptive cap; legacy generation performs that sample per plan week
- `difficulty = 0` excludes an exercise from generated plans

Inspect current assistance candidates:

```sql
SELECT epm.exercise_id,
       ex.name,
       epm.difficulty,
       epm.eligible_bench_assistance,
       epm.eligible_squat_assistance,
       epm.eligible_ohp_assistance,
       epm.eligible_deadlift_assistance
FROM exercise_programming_metadata epm
JOIN wger_exercise ex ON ex.id = epm.exercise_id
WHERE epm.eligible_bench_assistance
   OR epm.eligible_squat_assistance
   OR epm.eligible_ohp_assistance
   OR epm.eligible_deadlift_assistance
ORDER BY epm.difficulty, ex.name;
```

Add a new assistance movement:

```sql
UPDATE exercise_programming_metadata
SET difficulty = <difficulty_1_to_10>,
    eligible_squat_assistance = true,
    metadata_source = 'operator',
    updated_at = now()
WHERE exercise_id = <assistance_exercise_id>;
```

Remove one:

```sql
UPDATE exercise_programming_metadata
SET difficulty = 0
WHERE exercise_id = <exercise_id>;
```

Important:

- this changes future plan generation, not already persisted workouts
- because initial episode and legacy selection are random, adding one exercise does not guarantee selection; an existing managed episode never swaps its persisted assignment automatically
- the adaptive cap starts at `2` and changes through [scoped grants](strength_completion_contracts.md)
- if you want a fixed accessory prescription, change `PlanFactory` instead of just editing the pool

### 8.4 Change Core Movements

Core selection uses the same operator-managed metadata table.

The actual resolution order is:

1. `exercise_programming_metadata` rows with `eligible_core = true`
2. only rows with `difficulty BETWEEN 1 AND current_cap`
3. if no metadata candidates exist, the hard-coded curated defaults are used as a fail-closed fallback

That means WGER categories such as `Abs` are not enough to make an exercise programmable.

Safe operator options:

#### Option A: manage `exercise_programming_metadata` directly

Inspect it:

```sql
SELECT epm.exercise_id, ex.name, epm.difficulty
FROM exercise_programming_metadata epm
JOIN wger_exercise ex ON ex.id = epm.exercise_id
WHERE epm.eligible_core
ORDER BY epm.difficulty, ex.name;
```

Add a core exercise:

```sql
UPDATE exercise_programming_metadata
SET difficulty = <difficulty_1_to_10>,
    eligible_core = true,
    metadata_source = 'operator',
    updated_at = now()
WHERE exercise_id = <core_exercise_id>;
```

Remove one:

```sql
UPDATE exercise_programming_metadata
SET difficulty = 0,
    updated_at = now()
WHERE exercise_id = <core_exercise_id>;
```

This is the cleanest DB-backed way to control future core selection.

#### Option B: change the hard-coded default core pool

Edit `DEFAULT_CORE_POOL_DATA` in `pete_e/domain/schedule_rules.py`.

This is the most reliable route if you want predictable behaviour.

You can still inspect category candidates before adding safe choices to `exercise_programming_metadata`:

```sql
SELECT ex.id, ex.name, cat.name AS category
FROM wger_exercise ex
JOIN wger_category cat ON cat.id = ex.category_id
WHERE LOWER(cat.name) LIKE 'core%'
   OR LOWER(cat.name) LIKE 'abs%'
ORDER BY ex.name;
```

If you want a manual, deterministic current-plan change, edit the already persisted rows in `training_plan_workouts`.

### 8.5 Change Main Lifts or the Weekly Split

This is a code change, not just a DB tweak.

If you want to replace one of the canonical lifts, edit `pete_e/domain/schedule_rules.py`:

- `LIFT_CODE_BY_ID`
- `MAIN_LIFT_IDS`
- `MAIN_LIFT_BY_DOW`
- `TEST_WEEK_LIFT_ORDER`
- `TEST_WEEK_PCTS`
- `ASSISTANCE_POOL_DATA`
- `weight_slot_for_day`

Then update the supporting data:

1. make sure the new exercise exists in `wger_exercise`
2. mark it as a main lift if you want the catalogue to reflect reality
3. add matching `training_max` rows for its new `lift_code`

Example:

```sql
UPDATE wger_exercise
SET is_main_lift = true
WHERE id = <new_main_lift_id>;
```

### 8.6 Change Core Lifts System-Wide

If by "core lifts" you mean the main barbell lifts the whole system revolves around, there is one extra step beyond `schedule_rules.py`.

The current `sp_metrics_overview` migration history hard-codes the existing big four exercise IDs:

- squat `615`
- bench `73`
- deadlift `184`
- OHP `566`

If you replace those lifts system-wide and still want metrics output to show the new lifts, you must:

1. add a new ordered migration that replaces `sp_metrics_overview`
2. add its checksum and revision to `pete_e/migrations/manifest.json`
3. test previous-to-head, then deploy through `pete-schema upgrade`

Example deployment route:

```bash
pete-schema upgrade
pete-schema verify
```

Never edit or reapply an already-recorded migration. Function changes are forward
migrations and receive the same checksum, backup, and rollout controls as tables.

### 8.7 Change Percentages, Deloads, Reps, and Rest Times

For one athlete use [profile rest policies](profile_rest.md) and
`pete rest show --profile-id ID` followed by `pete rest replace rest.json`.
Only new generation uses these edits. Warm-ups have their own group.
The following edits change application defaults across profiles.

Edit `pete_e/domain/schedule_rules.py`:

- `_FIVE_THREE_ONE_TEMPLATE`
- `ASSISTANCE_1`
- `ASSISTANCE_2`
- `CORE_SCHEME`

That file controls:

- week-by-week percentages
- main-set rep schemes
- AMRAP flags
- weekly working-set rest defaults
- assistance set and rep defaults
- core set and rep defaults

### 8.8 Review training maxima

Use [leased assessment evidence](wger_evidence_contracts.md) and
[the scoped strength policy](scoped_strength_facts.md). The linked Stage 0
plan and exact input revisions govern managed assessment. Check the
profile, connection, window coverage, omissions and exercise UUIDs before
requesting reassessment. Exact retries preserve the original observation time.
Changed inputs can require reassessment. Manual rows, unverified historical
values and null-owned maxima cannot supply missing lifts. Neither loaded route
has an onboarding exemption. Do not edit assessment rows or bypass quarantine.

## 9. Adding New Exercises to the Catalogue

Preferred route:

```bash
python -m scripts.sync_wger_catalog
```

If the exercise exists upstream in wger, that is the cleanest way to get it locally.

If the exercise does not exist upstream and you want a local-only exercise:

1. insert a new `wger_exercise` row with a locally reserved integer ID
2. attach category, equipment, and muscle rows as needed
3. add or update the matching `exercise_programming_metadata` row if it should be programmable

Example local insert:

```sql
INSERT INTO wger_exercise (id, uuid, name, description, is_main_lift, category_id)
VALUES (
    900001,
    '11111111-1111-1111-1111-111111111111',
    'Steady State Run',
    'Local-only cardio entry used by Pete Eebot planning.',
    false,
    <category_id>
);
```

Practical advice:

- keep local-only IDs in a clearly reserved range such as `900000+`
- document them in the repo if they become part of plan generation
- avoid colliding with upstream wger IDs

## 10. Safe Workflow for Plan Surgery

When changing already persisted workouts:

1. identify the active `plan_id`
2. inspect the target `week_id`
3. export the current rows before editing
4. apply your `INSERT`, `UPDATE`, or `DELETE`; for an intentional strength prescription change, update `baseline_sets`/`baseline_rir` and effective `sets`/`rir` together
5. refresh `plan_muscle_volume` if analytics depend on the changed rows
6. if needed, re-export the week to wger

Quick export before editing:

```bash
pete db "SELECT * FROM training_plan_workouts WHERE week_id = <week_id>" --json-file week_backup.json
```

If you need to push the edited week back out, the cleanest operator route is usually to run the weekly review or invoke the relevant export path through code. Pete's automated paths use force overwrite to reassess idempotently and resend/replace the wger routine; force does not compound the readiness adjustment. See `docs/readiness_adjustments.md` for baseline, audit, and migration semantics.

## 11. API Operations

Start the API:

```bash
uvicorn pete_e.api:app --host 127.0.0.1 --port 8000
```

For production internet exposure, bind the app to localhost or a private
interface behind the TLS reverse proxy. Do not expose the Uvicorn port directly
to the public internet.

Available endpoints include:

- `GET /`
- `GET /metrics_overview?date=YYYY-MM-DD`
- `GET /plan_for_day?date=YYYY-MM-DD`
- `GET /plan_for_week?start_date=YYYY-MM-DD`
- `GET /status`
- `POST /sync?days=1&retries=3`
- `GET /logs?lines=100`
- `POST /run_pete_plan_async?weeks=4&start_date=YYYY-MM-DD`
- `POST /webhook`

For the full read/command/admin classification, see `docs/api_endpoint_inventory.md`.

Protected endpoints require:

- `X-API-Key: <PETEEEBOT_API_KEY>`

Do not send `PETEEEBOT_API_KEY` as a query parameter. API-key protected routes reject `?api_key=...`; header auth is the supported mechanism.

API responses include correlation headers:

- send `X-Correlation-ID` or `X-Request-ID` from clients when you have one
- if omitted, the API generates one
- responses include both `X-Correlation-ID` and `X-Request-ID`

Error responses use this envelope:

```json
{
  "error": {
    "code": "rate_limited",
    "message": "Rate limit exceeded for sync",
    "correlation_id": "example-request-id",
    "details": {
      "operation": "sync",
      "retry_after_seconds": 42
    }
  }
}
```

Command protection defaults (stored atomically in PostgreSQL and shared across
workers/restarts):

- command rate limit: `PETEEEBOT_COMMAND_RATE_LIMIT_MAX_REQUESTS=10` per `PETEEEBOT_COMMAND_RATE_LIMIT_WINDOW_SECONDS=60`
- broader per-operation limit multiplier: `PETEEEBOT_COMMAND_RATE_LIMIT_GLOBAL_MULTIPLIER=5`
- sync timeout: `PETEEEBOT_SYNC_TIMEOUT_SECONDS=300`, also overridable per request with `POST /sync?...&timeout=300`
- plan/deploy subprocess timeout: `PETEEEBOT_PROCESS_TIMEOUT_SECONDS=900`, with plan overridable per request using `timeout=`

Webhook requirements:

- `GITHUB_WEBHOOK_SECRET` must be configured
- `PETEEEBOT_GITHUB_REPOSITORY_ID=1044067254` identifies this repository immutably
- `PETEEEBOT_GITHUB_DEPLOY_REF=refs/heads/main` is the only allowed ref
- `PETEEEBOT_DEPLOY_GIT_REMOTE_URL` must exactly match `git remote get-url origin`
- `X-GitHub-Delivery` and the signed repository/event/ref/SHA identity are
  persisted uniquely before job dispatch
- `DEPLOY_SCRIPT_PATH` must point to an existing script
- GitHub must send a valid `X-Hub-Signature-256`

## 12. Troubleshooting

### A plan generates but target weights are blank

Cause:

- missing `training_max` rows for one or more `lift_code` values

Fix:

- inspect `training_max`
- insert a fresh TM row for the missing lift code

### `pete message --plan` says the active plan has finished

Cause:

- the active plan's `start_date` and `weeks` no longer cover today

Fix:

- generate the next block with `pete plan`
- or run the Sunday review flow

### You edited `exercise_programming_metadata` but the plan did not change

Cause:

- you changed metadata after the plan was already generated
- or the exercise is rated above the current profile cap in `strength_difficulty_current`

Fix:

- regenerate a new plan
- or directly edit `training_plan_workouts` for the current block

### You removed Blaze in code but Blaze is still showing up

Cause:

- the active plan already contains persisted Blaze rows

Fix:

- delete the current Blaze rows from `training_plan_workouts`
- future plan generations will reflect the code change

### You changed the main lifts and metrics still show the old ones

Cause:

- `sp_metrics_overview` still references the old exercise IDs

Fix:

- update the SQL function and apply it to the live DB

### Telegram commands do nothing

Check:

- `TELEGRAM_TOKEN`
- the private recipient binding, bot ID, profile slug and current operator assignment
- whether `pete telegram --listen-once` is actually being run by cron
- whether the listener offset file is stuck in an unexpected state

The offset file lives beside the main log path and is named `telegram_listener_offset.json`.

## 13. File and Table Reference

Code files you will most likely touch:

- `pete_e/domain/schedule_rules.py`
- `pete_e/domain/plan_factory.py`
- `pete_e/application/services.py`
- `pete_e/application/orchestrator.py`
- `pete_e/cli/messenger.py`
- `pete_e/api.py`
- `pete_e/migrations/manifest.json`
- `docs/schema_management.md`

DB tables you will most likely touch:

- `training_plans`
- `training_plan_weeks`
- `training_plan_workouts`
- `training_max`
- `strength_test_result`
- `exercise_programming_metadata`
- `strength_difficulty_current` and `strength_difficulty_grants`
- `wger_exercise`
- `wger_category`
- `wger_export_weeks` and `wger_export_intents`
- `plan_readiness_adjustments`

## 14. Practical Default Advice

If you only remember three operating rules, use these:

1. Change the DB for one-off plan edits. Change the code for generator behaviour.
2. Verify current assessed maxima for the exact owner before generating loaded plans.
3. When replacing the canonical lifts system-wide, update both `schedule_rules.py` and the SQL function surfaces that still encode the current big four.

## JEFIT history availability

J05 is offline only. In recent workouts, unavailable completed history means
Pete cannot verify the requested window. Leave training volume and completion
unknown. A successful test import cannot clear this state. Do not reconnect,
backfill, change the active source or enable a schedule to clear it. Preserve
all evidence and receipts. Existing Wger observations remain separate.
See [history gates](jefit_evidence_contracts.md#j05-scoped-history).

## J06 offline rehearsal checklist

Use only the [guarded synthetic exercise](testing.md#j06-source-switch).
There is no supported live switch or scheduler change. The earlier programme
and repair instructions do not apply to a fenced profile.

- [ ] Confirm an isolated disposable test server, synthetic profiles, stub
  transports and disabled sends. Identify the exact owner, source IDs,
  attested accounts and matching source/profile IANA zone. Record the
  boundary in UTC and local time. Stop on conflicting calendars or accounts.
- [ ] Stop new requests, scheduler polling, listeners and retries. Drain
  queued and running jobs, child processes and source leases. Obtain the
  exclusive installation and profile barriers. For both transitions also
  exclude new registrations and operation lock acquisition. Lock every
  binding of the selected owner in the same transaction as the inventory
  and marker. Stop on contention, even with no active jobs. An expired
  heartbeat alone cannot establish a drain.
- [ ] Inventory retained targets including unstarted and failed requests,
  application locks, plan receipts, pending deliveries, import attempts,
  revisions, Wger intents, objects and operations. Preserve identities and
  original payloads. Stop on any unresolved delivery, create, replacement
  or ownership question. Follow [recovery](durable_operation_recovery.md#j06-source-fence).
- [ ] Protect a consistent backup of database, release, manifest and matched
  synthetic credential directory separately. Restore a clone in isolation.
  Compare ledger checksums, profiles, bindings, histories, grants, plans,
  journals and receipts. Match each protected UUID file to its restored
  identity and check permissions and contents privately. Stop on missing,
  unexpected or changed files. Upgrade only the restore with the authoritative
  runner and verify probes. Keep the backup immutable.
- [ ] In the disposable fixture only, stage one profile. Check before, at
  and after midnight, wrong owner, overlap and outage. Keep excluded rows
  for review by provider, connection and revision. Leave JEFIT unavailable
  without independent proof. Never infer completion or transfer ownership.
- [ ] Rehearse startup, weekdays and Sunday without Wger credentials.
  Inspect scoped runs, health, meals, daily previews and job receipts.
  Verify no strength instructions, new plan, readiness change, Wger sync,
  exported operation or sent message. Verify a sibling remains unchanged.
- [ ] Drain again, preserve new observations, exercise the one-way rollback
  and verify both earlier command generations fail. Recheck sibling commands
  and observations, then run fresh synthetic health and report jobs. Compare
  the retained state again, allowing only expected additions. Keep outbound writes
  and production schedules off. Record exceptions and retain both snapshots.

**Stop here.** Actual activation requires separate provider verification,
a reviewed recovery plan and an explicit operator decision. Retirement
also requires documented cutover and a reviewed rollback window.

## J06V verification follow-up

The operator's [observations](jefit_rest_contract_v1.md#j06v-extension-v11)
inform a disabled client and a [proposed local save policy](jefit_evidence_contracts.md#j06v-review).
JEFIT owns all programming and execution. An intentionally shortened,
explicitly saved workout can qualify as performed. Never fill in the rest
of the routine. Do not paste a PAT, enable a schedule, change a binding,
import a browser session or use an environment variable as proof of scope.

For the next decision, review a separate trial proposal specifying the one
owner, protected read-only scope, Elite access, IANA zone, dates, consent,
request ceiling, shared quota enforcement and private evidence handling.
Require a new command identity and an independently reviewed approval record
with expiry and revocation before operational use. Stop on drift, hidden
logs, throttle, access failure, boundary mismatch, unexpected paging or
uncertain revisions. Preserve the original receipt. After an unexpected
empty result leave prior history intact and withhold completion. A persistent
personal-record badge cannot resolve absence. No automatic retries across
phases, Wger fallback, coaching changes or sends.

Trial authorization, approval of the save policy and production activation
are separate decisions. Keep the J06 checklist and rollback barriers. J07
requires verified cutover and a reviewed rollback window.

## J06T readiness review

Offline only. There is no live trial command to run. Require a new decision
on the [protocol](jefit_rest_contract_v1.md#j06t-offline-trial-protocol).

- Confirm one consenting owner, independently confirmed account, current
  Elite and exact read-only PAT issuance proof. Decline ambiguous scope.
  Do not supply credentials or private controls in chat.
- Review the independent verifier, revocation, protected trial-only source,
  approved account rate, all competing clients, clock health, absolute
  transport deadlines, privacy controls and recovery procedure.
- Approve exact adjacent populated historical dates, matching IANA zone,
  independent controls, retained UUID, request cap, expiry and reviewer.
  No additional probe, retry or schedule. Missing controls stop preparation.
- Stop on any anomaly including access loss, throttle, empty response,
  unexpected paging, omissions, cache uncertainty, boundary or unit drift,
  or disagreement with controls. Follow [recovery](durable_operation_recovery.md#j06t-trial-stop).
- Record only reviewed non-identifying conclusions. Review the one-day
  anomaly separately. Trial consent cannot approve the save policy, enable
  production history, authorize activation or begin retirement.

## J06L standalone operator trial

The operator reported agreement, three reservations, none unresolved and
closed admission. Preserve the stopped isolated ledger. The [runbook](jefit_trial_operator.md)
is historical. No further reads are authorized.

## J06A readiness checklist

No host action is due. J06B adds a [private owner console](jefit_read_operator.md) and a
local approved-history reader. No live grant or cutover has been issued. Before proposing enablement, complete these reviews separately.

1. **Production reads.** Review the exact build, backup restoration,
   revision 47 upgrade, least-privilege service and database roles, protected
   directory, retention, incident owner and independent proof source.
   Use a fresh generation of an independently verified read-only PAT for
   the intended Elite account and persisted profile. Never use chat, Git,
   process arguments, service defaults, a read/write PAT or trial storage.
   Bind the source calendar explicitly. Agree the closed dates, maximum
   span, account-wide request budget including external clients, expiry,
   maximum evidence age and stop authority. Review the actual secret
   provisioner, HTTPS transport, grant issuer and audit access before
   deployment. Obtain explicit operator approval for activation. Even an
   approved shadow capture cannot change Wger or supply completed history.
2. **Wger cutover.** Obtain separate explicit operator approval for the
   profile, read generation, unambiguous London midnight, reconciliation
   checklist and rollback window. Follow the J06 drain and backup checklist
   above under all barriers. Resolve pending and uncertain creates before
   switching. Commit the exact fence and decision together under exclusive
   locks. Reject pre-switch targets. Verify retained Wger history strictly
   before the boundary, no new Wger work, and a new post-boundary capture.
   Require the [owner review](jefit_evidence_contracts.md#j06a-local-review-policy-1)
   before publishing completed work. Check missing activity stays unknown.
3. **Recovery and retirement.** Stop on ambiguous identity, stale evidence,
   quota uncertainty, conflicts, mixed sources or any unexpected send.
   Follow [recovery](durable_operation_recovery.md#j06a-stop-and-recovery).
   Review the rollback window and verify cutover before considering J07.
   JEFIT owns all programming. Pete records performed work only.

## J06C shadow-read preflight

Use the [release checklist](jefit_read_operator.md#j06c-release-checklist)
for deployment, database, provisioning and shadow admission decisions.
A process alarm can end a capture without console output. Disable automatic
restarts and follow [interrupted exchange recovery](durable_operation_recovery.md#j06c-interrupted-exchange).
Wger cutover remains a separate decision under the J06 barriers.

## J06D daily activity

See [the daily procedure](jefit_read_operator.md#j06d-daily-reads).
Deployment and migration leave the reader off. The owner can inspect
normalized activity without reading JSON. Separate recurring authorization
and timer installation from the switch decision. Keep Wger restrictions,
retained commands and both ledgers. J07 remains blocked.
