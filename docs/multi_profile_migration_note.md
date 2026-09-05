# Optional Multi-Profile Migration Note

Phase 5.3 adds an optional coached-person profile abstraction. Browser `auth_users`
still represent people who can access the UI; `user_profiles` represent the
athlete/person whose training, health, and nutrition context is being viewed.

## Compatibility

- Existing single-user behavior remains the default.
- `training_plans.profile_id` and `nutrition_log.profile_id` now store nullable
  ownership at their aggregate roots. Plan weeks and workouts inherit plan
  ownership and do not duplicate the column. Health observations, Wger logs,
  and the general health summary remain global or unowned.
- If no database profile is configured, application services resolve the default
  profile from the existing `USER_DATE_OF_BIRTH`, `USER_HEIGHT_CM`,
  `USER_GOAL_WEIGHT_KG`, and `USER_TIMEZONE` settings.
- The migration inserts a `default` profile shell. Any missing database profile
  fields continue to fall back to the existing environment settings.
- Optional API profile selection is available on goal/coach state, plan
  day/week, plan-context, explicit decision-trace reads, nutrition create and
  explicit-ID update, and nutrition daily summary through the `profile` query
  parameter. Omitted selection remains principal-aware.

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
  `profiles:read:any` scope, preserving its existing access to all active profiles;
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

## Scheduled daily nutrition messages

Scheduled daily-sync delivery, CLI daily-summary and morning-report commands,
morning-report operations, summary previews, and Telegram `/summary` all use
the resolved active default profile. The trusted `morning-orchestrator` machine
principal resolves that profile before any nutrition aggregate is loaded. The
resolved profile ID is then used for both the deterministic nutrition line and
the structured coach-state nutrition context used by the voice composer.

For an active persisted default, profile-owned and authorized null-owned legacy
rows are combined once. Settings-only operation resolves a profile with
`id=None` and reads only the null-owned lane. The DAL rechecks persisted active
default state when it grants legacy access, so a stale, changed, or deactivated
default selection cannot broaden that access.

Profile resolution and profile-aware persistence failures fail closed for
nutrition: the optional nutrition content may be omitted under the existing
daily-message resilience contract, but no unrestricted global nutrition query
is attempted as a fallback. Health, running, adherence, exercise-difficulty,
and Wger inputs remain global or unowned and were not profile-scoped by this
change.

The unrestricted nutrition methods remain available for genuinely trusted,
non-profile-specific legacy compatibility code. Scheduled, CLI, preview, and
Telegram daily messages no longer use them.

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

Stage 8 code rollback would restore globally aggregated nutrition messaging and
is not safe for multi-profile output. Earlier profile-aware plan, API, browser,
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

Plan and nutrition ownership are now isolated at their aggregate roots. Before
storing multiple independent athletes in one database, add explicit nullable
`profile_id` columns and backfills only to the remaining global aggregates that
need isolation, then tighten their reads and writes around a resolved profile.
Health, running, adherence, exercise-difficulty, and Wger evidence remain global
or unowned; genuinely non-profile-specific trusted legacy nutrition consumers
retain their old methods, but profile-facing daily messaging does not use them.
Per-profile provider accounts and generation locks also remain future work.
