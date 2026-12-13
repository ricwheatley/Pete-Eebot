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

- [18 cutover](compatibility_retirement.md) also affects a single persisted profile.
- `training_plans.profile_id` and `nutrition_log.profile_id` store nullable
  ownership at their aggregate roots. Plan weeks and prescribed workouts inherit
  plan ownership and do not duplicate the column. Health source tables and the
  structured Apple `Workout` source carry nullable ownership. Wger logs and the
  mixed legacy `daily_summary`/`body_age_daily` models remain global.
- If no database profile is configured, application services resolve the default
  profile from the existing `USER_DATE_OF_BIRTH`, `USER_HEIGHT_CM`,
  `USER_GOAL_WEIGHT_KG`, and `USER_TIMEZONE` settings.
- The migration inserts a `default` profile shell. Missing personal fields stay empty.
  Review demographics and running goals before cutover.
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
plans are allowed. Only the settings-only identity may inspect the sole
active legacy plan. Plan metadata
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
exists in the old schema. Settings-only access is null-only. A persisted
profile always reads and edits its own rows exclusively. Profile deletion cascades owned nutrition rows and
leaves null-owned history intact. Profile-scoped partial unique indexes retain
fingerprint and client-event idempotency without allowing a duplicate lookup to
cross an ownership lane.

## Personal evidence after 18

The [consumer inventory](compatibility_retirement.md) covers every supported
surface and the separate operator and settings lanes. Commands keep their
retained profile, calendar, provider bindings, plan and recipients. New health
writes use the bound source. Old null observations remain unassigned.
Exact owner predicates precede aggregation of Withings, Apple runs, sleep,
heart rate, metrics and nutrition. An owned row missing one field stays
incomplete. Profile readers never query the mixed warehouse. Running identity
remains the reserved workout UUID, even when two sessions share a date.

Generation and readiness reuse the selected owner through [snapshot v1](plan_generation_context.md)
and plan lookup. Calibration, assessment, workload and completion follow
[scoped facts](scoped_strength_facts.md) and [reports](strength_completion_contracts.md).
No null training maxima, unverified owned maxima or global unlocks qualify.
Legacy plans cannot export. See [Wger recovery](wger_export_contracts.md).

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

Confirm the selected profile and its own values, including missing fields.
Repeat with an assigned browser session and check that a different unassigned
slug and its plan IDs are denied. Check null history separately under restricted
operator access.

## Rollback

Use the [maintenance window and recovery procedure](compatibility_retirement.md).
Keep profile tables and all dependent rows. Neither dropping the ownership
tables nor restoring mixed readers is a supported multi-profile rollback.
For remaining Wger work see the [delivery plan](refactor_delivery_plan.md).
