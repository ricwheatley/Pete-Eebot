# Retired planner settings

[R4C](training_retirement_handoffs/R4C.md) removes the experiment registry
and exercise selection controls. JEFIT owns session spacing, progression
and the four-week cycle. Pete still reports measured recovery and load.

Existing installations may leave these names in the shared environment.
Settings discards their values, including malformed values, before validation.
Unrelated unknown dotenv keys still fail validation.

- `PETEEEBOT_PLANNER_FEATURE_FLAGS` including the old `experimental_relaxed_session_spacing` switch
- `PROGRESSION_INCREMENT`, `PROGRESSION_DECREMENT`, `GLOBAL_BACKOFF_FACTOR`
- `ASSISTANCE_MAX_DIFFICULTY`
- `RECOVERY_SLEEP_THRESHOLD_MINUTES`, `RECOVERY_RHR_THRESHOLD`
- `VO2_HIGH_THRESHOLD`, `VO2_LOW_THRESHOLD`

There is no migration or manual restart for these keys. Leave other
settings such as `CYCLE_DAYS` and `HRV_ALLOWED_DECREASE` in place.
Old audit events remain searchable in [logs](logging_observability.md).
Changing a flag cannot restore planning. Follow the R4C recovery notes
for a release problem.
