# R0 · Where Pete still selects or changes training

[Handoff](R0.md) · [Release checks](R0_release.md) · GitHub main `bea59b0` (PR #197)

**Retire live reads first, command dependencies second and active state third.**
An active plan can still affect a switched profile in two independent ways.
The day and week previews retain old cardio. Even a report that ignores that
cardio can fail before rendering if the active plan changes. Deactivating rows
first would hide the first defect and trigger the second.

Evidence comes from code and synthetic tests. Production profile counts,
remaining dependencies and installed schedules are unknown. Paths below
are relative to `pete_e/`. Test names omit `test_` and `.py`.
[Contract tests](../../tests/test_training_retirement_r0.py) are marked **C** and
[PostgreSQL tests](../../tests/integration/test_training_retirement_r0_postgres.py) **PG**.

## Which source wins

- `infrastructure/workout_switch.load_switch` reads the profile's
  `workout_source_fences` and optional `workout_source_rollbacks`. Preserve the
  source zone and local midnight boundary when splitting historical evidence.
  A fence survives rollback. It disables programming even without a usable routine.
- `command_phase` checks the zone, operation and send/reply intent. Active
  JEFIT requires a cutover decision joined to a daily policy by grant and no
  rollback. The resulting `jefit:` actor phase permits delivery. Offline and
  rollback allow limited reads/sync and suppress delivery. A stale routine
  can still have an active command phase. Check its freshness separately.
  `domain/workout_switch.require_programming` checks the target phase and,
  when supplied, a profile switch. A missing command context alone proves nothing.
- Without a fence, programming remains reachable. Preserve the independent
  profile until its owner has a replacement. Keep historical observations on
  their original source and date. Never use a completed workout to fill an
  unknown prescription or infer missed training from missing uploads.

## Read paths

These reads do not write prescriptions. Command delivery and side effects are
covered below. All R1 changes must keep profile selection and output contracts.

| Caller and selection | Storage, visible result and dependency to preserve | Sprint and tests |
| --- | --- | --- |
| `api_routes/plan.py` day/week → `api_services.PlanService` → `PlanReadModel` → `PostgresDal._preview_rows` | Authenticated profile → effective active plan with episode check → weeks → workouts by date and optional exercise label. A fence retains `is_cardio` rows even after rollback. The service adds routine metadata separately. PG reproduces three legacy runs alongside one Wednesday JEFIT run, Monday rest and Tuesday unknown. Sibling retains only its own rows. | R1, PG, `plan_read_model`, `workout_switch`. Replace its old cardio expectation too. |
| CLI/web trainer preview or send → `Orchestrator._build_trainer_context` | DAL default is the command target when bound, otherwise the persisted default. Can use unscoped reader if unresolved. Same day rows become trainer text. Empty/error can become “Repos”. Require positive rest evidence. | R1, PG, `french_trainer_message`, `message_preview_fastapi_contract` |
| Daily summary and morning message → `_build_morning_training_guidance` | Skips local plan guidance for fenced targets or resolved switches. Otherwise reads day and active-plan context alongside health and running history. Keep recovery calculations and independent delivery checks. | R1/R2, `daily_summary_orchestrator_contract`, `morning_report_fastapi_contract` |
| Console home, Plan, Status and connections → `WebConsoleReadModel` / `MetricsService.training_dashboard` | Profile JEFIT status, stored routine on Plan and recent workout evidence. Routine order supplies no dates. Keep observation coverage and timestamps. No reason to add a Pete plan fallback. | R1, `web_console`, `jefit_daily` |
| Weekly plan preview/resend → `composition.provide_weekly_plan_message_builder` | Bound `jefit:` selects `RoutineMessageBuilder`. Current routine becomes an ordered list, stale/missing becomes unavailable. Requested week is not resolved to dates. Other construction can select active plan, week rows, rendering and optional voice. Preserve recipient controls and explicitly separate routine overview from dated schedule. | R1/R2, PG, `weekly_plan_message`, `weekly_plan_message_dependencies` |
| `/plan_decision_trace` → `decision_trace_for_profile` | Explicit profile, plan and week. Reads week trace from plan metadata. A matching profile can read inactive plans. The NULL legacy lane requires one active plan. No separate executable plan export found in scripts. Database dumps retain all rows. | R3, `plan_service`, `plan_persistence_integration`. Retest historical readback after migration. |

**Database compatibility risk.** The [profile migration](../../pete_e/migrations/20260903_profile_scope_training_plans.sql)
keeps a separate unique active-plan index for NULL ownership. Its two-argument
`sp_plan_for_day` and `sp_plan_for_week` functions can return that unowned
plan when a profile has none. They do not consult the source fence. PG proves
both functions return the synthetic global run while the application returns
no rows for either profile. Keep the exact-owner DAL queries in R1. No current
application caller of these functions was found. Identify any external SQL
consumers before R3. Schema probes still require both signatures, so removing
them in R4 would also require a reviewed migration and compatibility plan.

## Coaching contract review

[Contract](../../integrations/chatgpt/COACH_REPORTS.md) ·
[Worker](../../integrations/chatgpt/worker/index.js) ·
[Routes](../../pete_e/api_routes/metrics.py) ·
[Service](../../pete_e/application/api_services.py) ·
[Reports](../../pete_e/application/coach_reports.py)

Both ChatGPT reads use the exact v1 path, a single query pair, a hashed bearer
credential bound to one configured profile, an operation scope and a read limit.
No mixed API key, caller-selected profile or bearer fallback. Neither tool
schedules, amends, sends or fetches provider data. Keep the nutrition confirmation
contract separate.

| Read | Sources, clock and result | Preserve in R1 |
| --- | --- | --- |
| `get_coach_state` → `/api/v1/coach_state?date=YYYY-MM-DD` → `bound_coach_state` | Compact profile-local snapshot. 35 days of health, 14 days of workouts, plan context and shared `_derive_coach_state`. Returns readiness, derived metrics, baselines and quality. Strips readiness reasons and suppresses stale alerts. No schedule. | Exact requested date, small closed schema, no broader profile data. Test `coach_adapter`, C and worker. |
| Non-bearer `/coach_state` and separate `/plan_context` | Session/API-key access resolves an authorised profile. Full state also returns recent workouts, nutrition, goal, profile and plan context and can emit stale alerts. When DAL supports `jefit_status`, context uses current status even for historical dates and before the switch fallback. Other adapters can derive a cycle from active plans. | Do not widen the bearer response or infer historical routine from today's status. Cover both adapters and dates around cutover. |
| `get_coach_report` → `/api/v1/coach_report?report=morning` | Bearer only. Profile and goal resolved before the evidence snapshot. Local today, sleep delivery, recent observations, nutrition, trends, readiness reasons, restrictions, next seven days and confidence. Health lookback is 90 days switched or 180 otherwise, freshness stays at 35. | Keep recovery and data-quality gates. A switched profile has no Pete adaptive suggestion. Run guidance needs a dated, unsubstituted running session. Test C, `coach_reports`, `coach_reports_postgres` and worker. |
| Same tool with `report=weekly` | Compares two completed local calendar weeks, matching approved exercise identities. Upcoming calendar week differs from rolling `next_seven`. Observed, scheduled and owner-reported outcomes have separate provenance. | Context only, intensity withheld and run guidance inapplicable. Same tests including cross-week moves. |

**Compatibility finding.** `_jefit_plan_context` sets `deload_due=False` even
when unavailable. Derivation coerces to boolean. This also reaches morning
`pete.summary`. The worker validates closed shapes and requires a boolean.
Treat false as insufficient evidence for an assertion about deload. In R1
coordinate a versioned availability/unknown representation across both payloads,
the worker and its consumers before changing the wire format. Test old and new
consumers and reject mismatched dates, kinds, confidence and day counts.

**Reuse the calendar, keep separate projections.** `coach_reports._compose`
uses a repeatable-read evidence snapshot. `infrastructure/coach_reads.evidence`
bounds `coach_prescriptions` by profile, zone, grant, capture and sync time,
and `coach_approvals` by profile, zone and recording time.
`domain/coach_calendar.Calendar` applies effective revisions, weekday mappings,
moves, substitutions and outcomes. `coach_sessions.plan` returns an empty
Pete plan on a switch. Gate sessions by day status even when prior details
remain present. Stale or unmapped future dates are unknown. Share this dated
selection with R1 previews without calling the full report or copying the rules.
Keep `coach_quality.confidence`, evidence freshness and withholding decisions
authoritative even when readiness is green.

## Commands, schedules and retries

Every command row below inherits the profile command checks where dispatched
through `prepare_command`. Preserve authentication, roles, CSRF, confirmation,
rate limits, locks and audit at their existing boundaries.

| Entry and gate | Reads, writes and visible result | Sprint and tests |
| --- | --- | --- |
| POST `/run_pete_plan_async`, console `generate-plan` and `lets-begin`, CLI `plan` and `lets-begin` | API/session or confirmed operator action → target/job → CLI → orchestrator. Fences reject programming. Unfenced can replace a block or start an assessment. Return job status or command result. Retire controls and reject direct invocation. | R2/R4A, `api_cli_commands`, `web_console`, `strength_programme_orchestration` |
| `scripts/generate_plan.py` → saved `generate_plan` | Checks target, generation lock and episode eligibility. `PlanGenerationService.run` still calls cycle creation with `--dry-run`. Treat this as a local database write. Never use it to verify a release. | R2/R4B, `generate_plan_cli`, `plan_generation` |
| Telegram listener `/lets-begin`, `/summary`, `/sync` | Bot, user, chat, profile binding and active actor → `lets_begin`, summary `message_resend`, or one-day `daily`. Persist offset, deterministic update key, target, job and scoped reply. Keep summary and sync. | R2, `telegram_listener`, `profile_commands_integration` |
| Console `preview-message`, `resend-message`, `morning-report-preview`, `morning-report-send` and CLI `message`, `morning-report` | Build summary, trainer, weekly or morning text. Preview and send have different effects. Recheck source and recipient on delivery. Jobs can fail before rendering. | R1/R2, PG and both FastAPI contract suites above |
| `cli/profile_jobs.ProfileCommandGroup`, `profile-jobs retry`, subprocess and `profile_command_dispatch.execute_saved` | Restore original CLI arguments or reconstruct typed operation. Check original authority, zone, phase, source connections, job claim and target. Persist jobs, output and delivery state. Retire aliases and saved dispatch together. | R2, PG, `profile_commands_integration`, `workout_switch` |
| Cron `daily` Mon–Fri 05:40 and `startup` after 300 seconds at reboot | Active profiles, local slot, UUID5 per profile/operation/date, catch up during day, skip attempted jobs. Daily syncs then renders and conditionally sends. Startup maps to `sync`. Preserve source ingestion and retries. | R2, PG, `cron_schedule`, `profile_commands_integration` |
| Sunday 16:25 `sunday_review`, `scripts/run_sunday_review.py`, `scripts/weekly_calibration.py` alias | After execution checks, fenced `run_end_to_end_week` skips programming. Otherwise assess next Monday, apply adjustments and evaluate episode transition or four-week Sunday rollover. Can create new plan. | R2/R4A/B, C, PG, `sunday_review`, `weekly_calibration` |
| Sunday 20:30 `message_resend` | Separate scheduled target, plan slot and recipient journal. PG verifies both Sunday slot boundaries in London, repeat selection and two saved dispatches with one fake send. Preserve delivery when removing calibration. | R2, PG, `profile_commands_integration` |

**Retry defect.** In `infrastructure/command_target_repository.py`,
`PLAN_OPERATIONS` covers plan, generate_plan, both lets-begin spellings,
sunday_review, daily, message, both generic message actions and all three
morning-report forms. Preparation reads the profile's active plan and freezes
`profile_command_targets.initial_plan_id`. Execution rechecks under global
shared and profile advisory locks. A different ID, including absence, raises
`command_plan_changed` unless the target produced the active plan. PG proves
the failure on four operations. Plain sync and scheduled startup already avoid
this comparison. Telegram sync maps to daily and inherits it.

Remove the dependency at **both** stages for unrelated work. Retain the restricted foreign key from saved targets to initial plans.
Keep original actor checks, `application_jobs` claims, `profile_delivery_recipients`,
immutable `profile_command_messages` and per-recipient/chunk
`profile_command_deliveries`. Never automatically resend an uncertain attempt.
Use the existing cron generator. Preserve hourly JEFIT sessions, routine and
history at minutes 00/05/10, Apple monitoring, Telegram polling, backups and
heartbeat. They supply evidence or maintain the service independently.

## Storage and deletion boundaries

The audited migrations and SQL use shared relations and explicit ownership.
`user_profiles` and `auth_user_profiles` bind actors to profiles. These paths
do not rely on switching PostgreSQL schemas per user. Verify deployment topology
separately. Never infer ownership from a default profile or a single live user.

| Writer or reader | Ownership, changes and dependencies retained | Sprint and tests |
| --- | --- | --- |
| `application/services.PlanService`, plan factory, `infrastructure/plan_persistence` | Generation reads goal, health, exercise, equipment, rest and load evidence. Replaces active flag within exact profile or separate NULL legacy group. Inserts `training_plans` → `training_plan_weeks` → `training_plan_workouts`. Retain command link, targets, baseline, scheduled times, labels, equipment and rest provenance. | R3/R4B, `plan_persistence_integration`, `w04_performance`, `w05_rest` |
| `validation_service`, `ApplicationPlanService`, DAL adjustment and repair | Scoped assessment uses owned active plan. Legacy context can fall back by start date. Adjustment locks the week, excludes fenced owners, records hashes and decision in `plan_readiness_adjustments` and updates sets/RIR from baselines. Percentage target repair is a service seam with no direct route found. Keep trace and safety calculations. | R2/R4B, `weekly_calibration`, `plan_service` |
| `strength_programme` and programme repository | Profile-owned `strength_programme_episodes` → `strength_episode_stages` and `strength_slot_assignments`. Stage → generated plan uses deferred NO ACTION. An independent linked-plan delete fails at commit. Preserve predecessors, transitions and assessment/block links. Validate plan and stage together. `training_cycle` has no profile owner. Found schema verification only, runtime rollover uses plan dates. | R3/R4A, `strength_programme_integration`, `strength_programme_lifecycle` |
| Evidence, scoped strength and completion repositories, `coach_reads.reported_strength` | Keep `strength_test_result`, `training_max`, source assessment IDs, `wger_strength_assessments` and inputs, quarantine, reported workout links through week to owned plan, approved JEFIT history, revisions and events. NULL, superseded or unmatched evidence cannot become verified current load. Preserve historical comparisons, health, running and nutrition. | R3–R5, `profile_strength_evidence_integration`, `scoped_strength_facts_integration`, `strength_completion_integration`, `coach_reports_postgres` |

**Before R3** reconcile counts by confirmed fence, rollback, active plan,
active episode, outstanding targets and unknown ownership on a restored copy.
Record former active state and provenance. Prove repeatability, historical
readback, sibling isolation and previous-release compatibility. No automatic
changes to global or ambiguous rows. Do not delete records or edit applied migrations.
