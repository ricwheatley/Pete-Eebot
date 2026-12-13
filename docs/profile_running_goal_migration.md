# Profile-scoped running-goal operational migration

Stage 2 adds `profile_running_goals`, keyed by the stable `user_profiles.id`.
There can be at most one current row per profile. A present row is the complete,
authoritative transitional `RunningGoal`; null columns are values and are not
filled from settings.

The application does not copy `RUNNING_TARGET_RACE`, `RUNNING_RACE_DATE`,
`RUNNING_TARGET_TIME`, or `RUNNING_WEIGHT_LOSS_TARGET_KG` into PostgreSQL during
schema upgrade, startup, plan generation, or reporting. There is currently no
goal-editing UI, API, or CLI bootstrap command. [Delivery 18](compatibility_retirement.md) leaves a missing persisted
goal unavailable, including for the default. Only settings identity reads
the configured goal. Confirm each athlete's goal independently.

## Deliberate bootstrap

Persist only after confirming the intended profile by stable ID. Do not use a
display name as identity. Resolve the effective environment settings outside the
application, take the normal backup, and apply all four fields as one reviewed
record in a transaction. For example:

```sql
SELECT id, slug, display_name, is_default, is_active
FROM user_profiles
ORDER BY is_default DESC, id;

BEGIN;
INSERT INTO profile_running_goals (
    profile_id,
    target_race,
    race_date,
    target_time,
    weight_loss_target_kg
) VALUES (
    1,
    'marathon',
    DATE '2027-04-18',
    NULL,
    22.0
)
ON CONFLICT (profile_id) DO UPDATE
SET target_race = EXCLUDED.target_race,
    race_date = EXCLUDED.race_date,
    target_time = EXCLUDED.target_time,
    weight_loss_target_kg = EXCLUDED.weight_loss_target_kg,
    updated_at = now();
COMMIT;
```

Replace every example value, including the profile ID, with the reviewed values
for that installation. If a field is intentionally null, keep it null; the
resolver will not merge that field with settings. Verify `/api/v1/goal_state`
for the authorized profile before generating the next plan.

Removing a row leaves the goal unavailable. Such a change should
use the same backup and review process. This table is not the final Goal
Portfolio or Athlete Model and should not be expanded with unrelated coaching
state during this migration stage.
