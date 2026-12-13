# Compatibility retirement and retained data

Delivery 18, 2026-12-13. This is the current consumer inventory. It supersedes
earlier default and fallback policies. The cutover changes application access
on revision 39. No object, history or historical diagnostic is rewritten.

## Decision boundaries

An active default can select a profile within the requester's authority. It
cannot expand that profile's data. Every persisted ID selects only its own
rows. SQL null matches only null. A failed scoped lookup cannot switch lanes.
A supported personal operation starts at an authorized application boundary,
never at a raw repository method.

| Surface and callers | Disposition and reason | Regression evidence under tests |
| --- | --- | --- |
| ProfileService, goal state, RunningGoalResolver, profile list and snapshot v1 | Keep persisted demographic gaps empty. No inherited settings, fixed personal race markers or assumed age 40. A missing owned goal is unavailable, an existing row including nulls is authoritative. Settings supply only the settings identity. Creation can use the configured zone as an explicit initial calendar. | application/test_profile_service.py, test_running_goal.py, test_plan_generation_context.py, test_profile_scoped_health.py |
| Both HTTP mounts, console trends, coach state, recent workouts, morning and trainer reports, planning and recovery | ProfileHealthReader and ProfileRunningReader read Withings daily, Apple metrics, heart rate, sleep and Workout before aggregation. Child heart-rate rows inherit the globally reserved workout UUID. No legacy fill, even for a missing metric. Drop DAL global daily, history, metrics overview, strength overview/history and recent running/strength readers, and MetricsService overview/daily_summary. Generic trend and narrative ports consume already scoped rows. | test_profile_authorization_contract.py, test_web_console.py, integration/test_postgres_integration.py, application/test_orchestrator_messages.py |
| Nutrition API, console, daily message and coach context | Exact owner on insert, duplicate, summaries, logs, lock and update. Old NutritionService and build_nutrition_context calls have no routed personal consumer. Their PostgresDal siblings now delegate to null-only methods for local compatibility. | application/test_nutrition_service.py, test_profile_scoped_daily_summary.py, integration/test_postgres_integration.py |
| Plan context, day/week, Sunday review, replacement, weekly and morning previews, console and explicit trace | Exact active owner, date and episode link. Missing plans stay missing. No legacy fallback by start date, week or ID. Historical trace requires exact ownership. Removed unrestricted API service and read-model trace adapters. Internal week rows, owner lookup and export trace annotation remain for already selected plan IDs. Commands restrict week rows, trace and readiness writes to the retained profile. Diagnostics cannot select a source or authorize replacement. | application/test_plan_read_model.py, integration/test_plan_persistence_integration.py, test_coordinator_prescriptions.py, test_wger_exports_integration.py |
| PlanService, strength lifecycle, readiness, calibration and assessment | Reject saving a persisted athlete's snapshot into the null lane. Episode start checks the exact owner even without a command. Retire alternate block/test constructors, insert_workout, week-ID map, has_any_plan and apply_plan_backoff. Validation discards adapter history without scoped health. Progression never queries global metrics. Plan adjustments still use immutable baselines and the transactional ledger. | test_plan_service.py, application/test_strength_programme_lifecycle.py, test_validation_service.py, integration/test_readiness_adjustment_integration.py |
| Strength history, adherence, workload, difficulty and unlocks | Remove old date/exercise completion SQL, duplicate threshold code, global workload/adherence ports and both muscle-volume getters. Keep leased source facts, compatible proxies, revision checks, exact reports, corrections and grants. Existing episode assignments remain stable. Unknown load and empty repetitions cannot establish zero. | domain/test_strength_difficulty.py, integration/test_scoped_strength_facts_integration.py, test_strength_completion_integration.py, test_wger_evidence_integration.py |
| CLI, both HTTP mounts, browser jobs, scheduler, Telegram, scripts/generate_plan.py, run_sunday_review.py and its weekly_calibration.py alias | Keep [command admission, execution and delivery](profile_command_contracts.md). Retries retain actor, calendar, owner, plan, sources and recipients. Live revocation stops work. Reuse receipts and locks. Never replay an uncertain send or remote create. | integration/test_profile_commands_integration.py, test_job_ownership_integration.py, test_provider_connections_integration.py, test_wger_exports_integration.py |

The optional domain ContextAssembler is a fixture adapter with separately
injected providers. It has no production discovery role. The application
assembler remains the only discovery policy. No second planner, cutoffs or
evidence refresh on exact retry. See [snapshot v1](plan_generation_context.md)
and [effective prescriptions](unified_global_planner.md).

## Exceptions and retained operations

* **Settings-only and local legacy work.** A trusted global reader without a
  persisted selection can see unassigned history. This includes a settings-only
  installation and the existing fallback for an absent default or settings slug.
  An assigned browser principal cannot use this escape. No command runs there.
  Preserve null-only nutrition, health, running, plan save/read, sole active
  trace and latest null test/TM paths for that separate history. Legacy lift
  lookup, local log append, unverified assessment, calibration and percentage
  repair remain local maintenance only. The compatibility target update now
  joins back to null plans and rolls back a mixed batch. Owned repair rejects
  before sync. Null plans cannot export. Unverified owned TM/result writers
  cannot supersede verified facts. Neither loaded gate has a bootstrap exception.
* **Shared catalogue.** CatalogSyncService, scripts/sync_wger_catalog.py,
  ingredient export, programming pools, equipment/category/muscle relations,
  UUID performance metadata and schedule templates describe shared resources.
  They confer no personal difficulty, completion, account or equipment authority.
  Only the immutable operator-attested Wger slot executes. The old wger_logs,
  global unlock state, wger_export_log and import checkpoints are historical.
  No migration adopts them. Keep source leases, UUID checks, credential rotation,
  revision/coverage history, omissions, moved IDs and journaled exact-ID recovery.
* **Warehouse.** Keep daily_summary, body_age_daily, sp_refresh_daily_summary,
  sp_upsert_body_age and its range wrapper for installation analytics. Their
  global birth date and cross-owner aggregates are unsuitable for coaching.
  Likewise sp_metrics_overview, sp_get_daily_metric_overview and
  sp_get_exercise_volume_overview have no application decision caller.
  plan_muscle_volume spans plans and actual_muscle_volume uses old logs.
  Neither view establishes adherence. DailySync refreshes summary/body age and
  conditionally actuals, successful non-dry Wger sync refreshes range and actuals,
  nutrition edits refresh affected dates, and progression refreshes planned
  volume after persistence. Retain lock 1600160018 and existing failure reporting.
  A refresh error can affect job status after source commit. Recovery must reuse
  the import identity. See daily sync characterization and Wger sync tests.
* **SQL and diagnostics.** Both date-only and date/profile overloads of
  sp_plan_for_day and sp_plan_for_week remain for installed schema compatibility.
  They can include later weeks, omit details or fall back to legacy plans.
  Never use them for presentation. training_cycle and training_blocks remain
  for historic inspection and schema compatibility. No runtime lifecycle uses
  them. Old cycle test doubles have no production port. scripts/run_ready.sql
  reads all athletes. Restrict it, database access, logs, coach payloads,
  job history, backups and credential diagnostics to authorized operators.
  Global status and empty notes retain global gates. check_auth, Withings
  inspection, heartbeat, backup/upload, host notification and cron installation
  scripts are administrative tools, never coaching inputs or recipient routes.
  In particular, do not use standalone token inspection against an active bound
  source or send personal content through scripts/send_telegram_message.py.

These exceptions preclude a blanket database or installation isolation claim.
Tests cover supported entry points. Direct SQL, custom adapters, privileged
host access, old binaries and unknown external consumers are outside that proof.

## Migration window, export and rollback

1. Schedule a write pause. Stop triggers, listeners and workers, drain jobs,
   record release SHA, ledger, in-flight targets, receipts and unknown external
   outcomes. Inventory external reports, grants and cron outside this repo.
   Review gaps by stable owner ID. Expect fewer rows for former defaults.
   Obtain explicitly confirmed profile settings and goals separately. Never
   relabel old history or turn an observation into completion.
2. Use a restricted backup role and protected storage. Take a consistent full
   custom archive with `pg_dump -Fc --file=before18.dump "$DATABASE_URL"`,
   checksum it with `sha256sum before18.dump`, and retain the checksum, schema
   manifest, role definitions and required decryption keys separately. Encrypt
   the archive and restrict access. Verify the checksum and rehearse
   `pg_restore --exit-on-error --single-transaction --dbname="$EMPTY_CLONE" before18.dump`
   on an isolated empty database with matching roles and no live integrations.
   Compare row counts by owner including null, keys, grants, command and source
   pointers, journals and sample exact records. Preserve all revisions, old
   plans, cycle rows, quarantines and correction chains through the rollback
   window and until approved retention review. A personal export requires
   separate authority and explicit owner predicates through parent keys.
   Exclude null rows, other owners, mixed analytics, tokens and operator logs.
   A whole backup is never a personal export.
3. On the clone run `pete-schema status`, `pete-schema upgrade`, repeat upgrade,
   then `pete-schema verify` with the runtime role. Follow [schema management](schema_management.md)
   for untracked or incomplete installations. Check all 39 checksums, test
   overlapping users and revoked assignments, compare preview and offline
   export, then repeat approved checks during cutover. No reset or downgrade.
4. Switch all processes together. On any leak, missing receipt or unexplained
   delta, stop admission and preserve the post-cutover database. The matching
   17b binary can read revision 39 for isolated recovery only. Its public
   fallback paths are unsafe for multi-profile service. Keep those routes and
   automation disabled until a corrected build passes the same checks.
   Prefer a forward fix. Restore a matched backup only under an approved
   recovery plan reconciling intervening writes and external effects. Database
   restore cannot undo a remote write or send. Never replay uncertain effects.

No destructive retirement is authorized here. Any later drop requires a
separate reviewed runner revision after dependency sign-off, tested archival
restore and rollback, and a completed retention window. No live cutover,
production backup or restore has been performed.
