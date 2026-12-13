# Optional Multi-Profile Migration Note

[Step 16](profile_command_contracts.md) supersedes the default-following
automation descriptions below. Commands require active persisted ownership,
freeze sources and recipients, and exclude mixed legacy personal reads.
Existing jobs remain unscoped. Step 15 supplies [explicit completion and
grants](strength_completion_contracts.md).

The current strength boundary is documented in [15's scoped strength
contract](scoped_strength_facts.md). It supersedes earlier global-strength and
null-TM fallback descriptions. Secondary Wger execution remains disabled, and
new personal unlocks remain unavailable without completion linkage. Existing
prescriptions/history are retained; no automatic ownership adoption occurs.

For the remaining implementation sequence, acceptance criteria and chat handoffs,
see the [working refactor delivery plan](refactor_delivery_plan.md). This note
describes migration behaviour; the working plan tracks future delivery status.

Phase 5.3 adds an optional coached-person profile abstraction. Browser `auth_users`
still represent people who can access the UI; `user_profiles` represent the
athlete/person whose training, health, and nutrition context is being viewed.

## Compatibility

- Existing single-user behavior remains the default.
- `training_plans.profile_id` and `nutrition_log.profile_id` store nullable
  ownership at their aggregate roots. Plan weeks and prescribed workouts inherit
  plan ownership and do not duplicate the column. Health source tables and the
  structured Apple `Workout` source carry nullable ownership. Wger logs and the
  mixed legacy `daily_summary`/`body_age_daily` models remain global.
- If no database profile is configured, application services resolve the default
  profile from the existing `USER_DATE_OF_BIRTH`, `USER_HEIGHT_CM`,
  `USER_GOAL_WEIGHT_KG`, and `USER_TIMEZONE` settings.
- The migration inserts a `default` profile shell. Any missing database profile
  fields continue to fall back to the existing environment settings.
- Optional API profile selection is available on metrics overview, daily
  summary, recent workouts, goal/coach state, plan day/week, plan-context, explicit
  decision-trace reads, nutrition create and explicit-ID update, and nutrition
  daily summary through the `profile` query parameter. Omitted selection
  remains principal-aware.

## Authorization semantics

Profile-derived metadata is resolved with an explicit authenticated principal at
the application-service boundary:

- `owner` browser users may read every active profile;
- `operator` and `read_only` browser users may read only profiles joined to them
  through `auth_user_profiles`;
- when a non-owner omits `profile`, Pete selects the assigned global default, or
  the first assigned active profile if the global default is not assigned;
- a non-owner with no assignment receives `404 profile_not_found`;
- an explicit missing slug and an existing but unassigned slug return the same
  `404 profile_not_found` response so the API does not disclose profile existence;
- the configured `PETEEEBOT_API_KEY` is a trusted machine client with the explicit
  `profiles:read:any` scope and `commands:execute:global`, preserving its trusted
  global read/command access;
- trusted local CLI and orchestrator reads use named machine principals with the
  same read scope. They do not obtain access through a missing browser user.

Assignment-scoped lookups join `auth_user_profiles` to `user_profiles` in the
repository query. Application services require the principal even when invoked
outside FastAPI, so direct calls cannot bypass profile authorization.

Explicit plan-ID reads add a second boundary after profile resolution. A caller
does not gain authority by knowing `plan_id`: the persistence query must match
the resolved profile to `training_plans.profile_id`. Owned active and historical
plans are allowed. Null-owned plans are allowed only as the current effective
legacy fallback, never as an implicit historical assignment to every profile.
An active owned plan or active managed episode prevents that fallback, and a
settings-only identity can read only the sole active legacy plan. Plan metadata
is diagnostic and cannot establish ownership. Missing and wrong-profile plans
both return `404 plan_not_found`, just as missing and unassigned profile slugs
share `404 profile_not_found`.

Nutrition logs use persisted ownership independently of plan ownership. New
profile-facing writes store exactly the profile ID returned by
`ProfileService`; neither `profile_id` in a body nor source/context metadata is
accepted as authority. A known nutrition `log_id` is likewise only a locator:
the persistence update must match the resolved profile. Missing and
wrong-profile IDs share `404 nutrition_log_not_found`, so the response does not
disclose whether the row exists, its owner, or its legacy status.

Historical nutrition rows remain null-owned because no authoritative owner
exists in the old schema. A settings-only identity can use that lane. When a
persisted profile is active and currently marked as the single global default,
its reads and aggregates include owned rows plus null-owned history and it may
update either; each row is selected once. Non-default profiles can access only
their owned rows. Default/active status is tested from persisted database state,
not a caller-supplied slug. Profile deletion cascades owned nutrition rows and
leaves null-owned history intact. Profile-scoped partial unique indexes retain
fingerprint and client-event idempotency without allowing a duplicate lookup to
cross an ownership lane.

## Scheduled daily nutrition and health messages

Scheduled daily-sync delivery, CLI daily-summary and morning-report commands,
morning-report operations, summary previews, and Telegram `/summary` all use
the resolved active default profile. The trusted `morning-orchestrator` machine
principal resolves that profile before any nutrition aggregate is loaded. The
resolved profile ID is then used for nutrition, health, and structured
coach-state context used by the voice composer.

For an active persisted default, profile-owned and authorized null-owned legacy
rows are combined once. Settings-only operation resolves a profile with
`id=None` and reads only the null-owned lane. The DAL rechecks persisted active
default state when it grants legacy access, so a stale, changed, or deactivated
default selection cannot broaden that access.

Health ownership follows the same nullable compatibility policy. Existing rows
remain null-owned because device IDs, provider labels, Telegram identity,
display names, source strings, and request metadata are not ownership evidence.
Scheduled Withings and Apple Health ingestion resolves the effective default
before writing: a persisted default writes its ID, while settings-only operation
writes null. A resolution or scoped persistence failure does not retry in a
global or null lane.

The active persisted default reads its owned health rows plus authorized legacy
rows. A different persisted profile reads owned rows only, and a settings-only
profile reads null-owned rows only. Current `is_active` and `is_default` state is
rechecked in the health query. Changing or deactivating the default therefore
cannot reveal the former default's owned rows.

Deduplication happens before aggregation. The natural keys are date for
`withings_daily`, Withings group ID for `withings_measure_groups`,
metric/device/timestamp for Apple `DailyMetric`, and device/date for Apple
heart-rate and sleep summaries. For an identical key the owned row wins;
legacy data can fill a metric that is genuinely missing from the owned row.
Distinct authorized observations keep the existing sum/average semantics.
Partial unique indexes preserve idempotent upserts separately in the owned and
null lanes while allowing both lanes to contain the same natural key.

The scoped source history supplies deterministic health wording, supplemental
recovery and body-age lines, voice required facts, recent coach-state context,
historical health trends, `GET /metrics_overview`, and `GET /daily_summary`.
Body age is calculated from scoped source history. Those consumers do not read
the globally mixed `daily_summary` or `body_age_daily` rows.

Profile resolution and profile-aware persistence/read failures fail closed:
optional nutrition or health content may be omitted under the existing
daily-message resilience contract, but no unrestricted global query is
attempted as a fallback. Required health sync, plan, and messaging failures are
not weakened.

The unrestricted nutrition methods and `get_daily_summary`,
`get_historical_data`, `get_historical_metrics`, and `get_metrics_overview`
remain only for trusted non-profile-specific compatibility adapters and legacy
analytics. The global `sp_refresh_daily_summary` and body-age refresh remain
because sync still maintains the old warehouse models and older offline/body-
age analysis contracts still use them. Scheduled, CLI, preview, Telegram,
coach-state, profile-aware API, plan-generation, managed calibration, and
readiness output do not use those mixed rows.

## Planning, calibration, and readiness health

Stage 10 carries the authoritative profile selected by a managed strength
episode or persisted plan into health loading. An explicit profile-owned plan
continues to use its owner after the default changes; the workflow never
independently asks for a new default. Entry points without an owned aggregate
resolve the effective default once. Null-owned legacy plans remain in the
settings/null lane rather than being assigned to an arbitrary persisted
profile.

Normal and strength-test plan generation, progression calibration, managed
Sunday review, readiness assessment, Wger export assessment, and morning
training guidance now read health/recovery observations through
`ProfileHealthReader`. The same default-owned, authorized-legacy, non-default,
settings-only, and owned-over-legacy rules described above apply. Historical
windows contain only authorized source observations. A scoped failure never
falls back to the unrestricted summary; optional health keeps the established
sparse/insufficient-data behavior, while required managed readiness keeps its
error contract.

Stage 11 applies the same handoff to structured Apple running observations.
Normal legacy generation resolves the effective default once. Managed
assessment/block generation, Sunday rollover, and persisted-plan morning
guidance inherit the exact episode or plan owner and never resolve a newer
default afterward. CLI `plan`/`lets-begin`, API/browser plan jobs, and scheduled
automation all reach those same boundaries. `MetricsService.coach_state` reuses
its already-authorized profile for run-load reporting.

The active persisted default may read owned `Workout` rows plus authorized
null-owned legacy rows. A non-default or inactive persisted profile reads only
owned rows; settings-only identity (`id=None`) reads only null-owned rows.
Changing or deactivating the default changes legacy eligibility without
exposing another profile's owned workouts. No row is backfilled, copied, or
assigned from device, activity, date, request, Telegram, or display metadata.

Apple `workout_id` is already the table primary key and is the stable provider
natural identity. A collision under another selected owner does not reassign or
mutate the existing workout or child samples. Different UUIDs remain distinct
even on the same date with the same type or distance. Because the provider
identity is globally unique in the existing schema, an owned and legacy copy of
the exact same identity cannot coexist; the scoped query nevertheless ranks
owned rows first and returns each identity once.

`ProfileRunningReader` calls only
`get_recent_running_workouts_for_profile`. Optional failures preserve empty or
insufficient-running-history behavior and never retry through unrestricted
`get_recent_running_workouts`, `daily_summary`, or another mixed aggregate. The
legacy `GET /recent_workouts` report and `scripts/run_ready.sql` diagnostic
remain unrestricted because neither feeds a coaching decision. No global
workout refresh or derived running model is needed by scoped planning.

Planning remains deliberately hybrid. Health and structured running are
profile-scoped; 13a/13b/14 now scope Wger connections, export and raw evidence/
assessment inputs. Strength workload/volume, adherence and exercise difficulty
remain transitional global facts. Shared exercise catalogue metadata remains shared. Prescriptions inherit persisted
plan ownership. Plan-generation provenance and unified-planner traces
state that split and do not describe the result as fully profile-isolated.
Per-profile provider credentials are implemented in 13a. Remaining prescription
correctness in `docs/wger_prescription_correctness_roadmap.md` is future work.

Assign every non-owner browser user before expecting profile-derived console or
API reads to succeed. For example:

```sql
INSERT INTO auth_user_profiles (user_id, profile_id)
SELECT u.id, p.id
FROM auth_users AS u
CROSS JOIN user_profiles AS p
WHERE u.username_normalized = 'coach-reader'
  AND p.slug = 'default'
ON CONFLICT DO NOTHING;
```

An absent assignment is intentionally deny-by-default, including for users that
were created before this authorization hardening.

## Apply

Back up first, then apply and verify the authoritative migration head:

```bash
scripts/backup_db.sh
pete-schema upgrade
pete-schema verify
```

Smoke checks:

```bash
pete status
curl -sS -H "X-API-Key: $PETEEEBOT_API_KEY" \
  "http://127.0.0.1:8000/api/v1/goal_state"
curl -sS -H "X-API-Key: $PETEEEBOT_API_KEY" \
  "http://127.0.0.1:8000/api/v1/coach_state?date=$(date +%F)"
curl -sS -H "X-API-Key: $PETEEEBOT_API_KEY" \
  "http://127.0.0.1:8000/api/v1/nutrition/daily-summary?date=$(date +%F)"
```

Expected result: machine-key responses include a `profile` object with slug
`default`, and the body-composition goal still reflects the existing `USER_*`
settings. Browser-session smoke tests must use a user assigned to that profile.

## Rollback

Stage 11 adds nullable `Workout.profile_id`; existing rows remain null-owned.
Rolling back only its code would restore global planning/morning running input
and is not safe for multi-profile decisions. Stage 10 has no schema migration;
rolling it back would likewise restore global planning/readiness health. A Stage
9 code rollback would also restore globally aggregated health messaging.
Earlier profile-aware plan, API, browser,
coach-state, and nutrition workflows also depend on the profile tables. Only
after rolling the application back before those stages, and confirming that no
profile-owned data must be preserved, can the schema be removed:

```sql
DROP TABLE IF EXISTS auth_user_profiles CASCADE;
DROP TABLE IF EXISTS user_profiles CASCADE;
```

Do not drop these tables if you have already created additional profiles that you
need to preserve. Export them first:

```bash
psql "$DATABASE_URL" -c "\copy user_profiles TO 'user_profiles_backup.csv' CSV HEADER"
psql "$DATABASE_URL" -c "\copy auth_user_profiles TO 'auth_user_profiles_backup.csv' CSV HEADER"
```

## Future Profile-Scoped Data

Plan, nutrition, and health observations used for daily coaching, planning,
calibration, and readiness now have a profile-scoped path. Structured running
also has a profile-scoped path. Adherence, exercise
difficulty and legacy mixed summary models remain transitional global inputs.
13a/13b/14 now isolate provider selection, exports and Wger evidence/assessment.
Scoped derived facts and null-TM eligibility remain in 15; generation locks and
staged Wger prescription correctness retain their later deliverables.


## Deliverable 12 access restrictions

See [initial authority contracts and consumer audit](profile_authority_contracts.md).
Recent workouts now require an authenticated, authorized profile and return
scoped running plus explicitly unavailable strength, including for owners and
machine keys. Public profile health reports also omit the global strength join.
Global operational reports require global-read authority; unscoped commands and
previews require owner/global-command authority. Assignment-scoped operators
retain profile reads and nutrition operations, but cannot enqueue global plan or
provider/message workflows. Existing global CLI/scheduled compatibility remains
transitional until 14/15/16. There is no schema change in 12; reverting its code
reopens these access gaps and is not an acceptable multi-profile rollback.


## 13a source transition

[Provider connection contracts](provider_connection_contracts.md) now own explicit
Withings/Dropbox/Wger binding, credential rotation, source checkpoints and lifecycle
policy. New ingestion follows its immutable binding rather than the current
default. Migration does not attribute existing records or adopt global checkpoints.
One lifetime connection per provider/profile is supported; additional Wger execution
remains disabled until all applicable selection/export/evidence/consumer gates pass. Existing health/running legacy-read eligibility,
12 authority gates and explicitly unavailable public strength remain unchanged.

## 14 evidence and historical results

[Owned Wger evidence](wger_evidence_contracts.md) retains legacy logs separately,
scopes reconciliation including empty windows, and records omissions/availability
and exact managed assessment provenance. Every pre-14 owned result/TM is retained
and quarantined without source inference; managed TM reads exclude unverified
owned values. Existing null-owned TM eligibility remains for 15 to settle. Legacy
strength-derived views do not include new owned imports. Public strength stays
unavailable and additional Wger accounts remain execution-disabled.
