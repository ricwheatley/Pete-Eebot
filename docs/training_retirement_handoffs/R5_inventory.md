# R5 · What remains after retirement

[Verification record](R5.md) · [Original dependency audit](R0_inventory.md) · [Cutover receipts](R3.md)

Applies from [#205](https://github.com/ricwheatley/Pete-Eebot/pull/205),
schema revision 57. JEFIT controls prescriptions, progression, periodisation
and any deload. Pete reads the current routine and dated approvals, keeps
history, and assesses evidence and safety. A four-week cycle supplies no
phase decision. Future targets can change when JEFIT refreshes them.

## Client contracts

| Owner and surface | Compatibility and meaning |
| --- | --- |
| [MetricsService](../../pete_e/application/api_services.py) and [ChatGPT worker](../../integrations/chatgpt/worker/index.js) | The compact state and morning state keep `summary.deload_due` as a required boolean fixed to false. It conveys no information about JEFIT's phase. Compact state supplies no schedule. Change this shape only with coordinated API and worker tests. |
| Plan context and [dated previews](../../pete_e/application/dated_training.py) | A fenced profile has `active_plan=null` and a dated `jefit_schedule`. Empty legacy rows do not mean rest. Preserve current routine, freshness and provisional flags. Where a legacy calendar is returned, the week is observational. `mesocycle`, `strength_phase` and `next_deload_week_number` cannot prescribe training. |
| [Report builder](../../pete_e/application/coach_reports.py) and [calendar](../../pete_e/domain/coach_calendar.py) | Use `next_seven[].jefit`, weekly `upcoming_jefit` and each review week's `jefit`. Respect effective revision, approved mapping, moves and substitutions. `fixed_jefit_routine` alone supplies no dates. Stale future dates stay unknown. Preserve explicit rest and dated recovery windows. |
| [Report calendars](../../pete_e/application/coach_sessions.py) | On cutover, `fixed_plan`, `current_plan_view`, `upcoming`, `plan_status`, `items`, `cycle_week` and the `active_plan` source label remain for clients. Expect no Pete targets and no `adaptive_suggestion`. `original_plan` stays unknown. Distinguish recorded activity, operator reports and scheduled sessions. |
| [Retired commands](../../pete_e/application/retired_programming.py) and [scheduler](../../pete_e/cli/profile_jobs.py) | Old route parameters, scripts and saved command identities preserve explicit denials. Invalid legacy duration is rejected before a valid retired request would return conflict. Do not retry old targets. A weekly `message_resend` of type `plan` still delivers a read-only summary. |
| [Historical snapshots](../../pete_e/domain/plan_generation_context.py) | Keep v1/v2 hash inputs, including the historic eligibility bit. Diagnostics report loaded planning disabled. No production assembler registration. Keep the [low-level mapper](../../pete_e/infrastructure/plan_persistence.py) for historical fixtures and persistence contracts. R4B guards against runtime save calls. |

## Retained PostgreSQL data

Owners below are responsible for the indicated reads or evidence. Use the
authenticated profile, the exact row links and source boundary. Neither a
default user nor one active profile establishes ownership of unassigned rows.
Keep access checks even when the caller uses a dedicated database schema.

| Owner | Records and limits |
| --- | --- |
| Profile and provider services | `user_profiles`, `auth_user_profiles`, `provider_connections`, `workout_source_fences`, `workout_source_rollbacks`, `jefit_cutover_decisions`, `jefit_read_grants` and `jefit_daily_policies` establish scope and source authority. A fence survives rollback. |
| JEFIT ingestion and [coach reads](../../pete_e/infrastructure/coach_reads.py) | Retain `jefit_imports`, `jefit_sessions`, `jefit_routines`, `coach_prescriptions` and `coach_approvals`. Preserve the `jefit_logs`, `jefit_sets` and `jefit_current_observations` views. Match grant, profile, zone, capture cutoff and effective date. Keep observations distinct from revision history and operator decisions. |
| [R3 migration](../../pete_e/migrations/20261228_training_retirement.sql) and [release diagnostics](../../pete_e/infrastructure/release_reads.py) | `training_retirements` preserves prior active state and IDs. The migration runs once. Investigate skipped profiles separately. `training_cycle` and `training_blocks` are global legacy rows. An active global flag neither identifies a profile nor starts a job. |
| [Plan history](../../pete_e/infrastructure/postgres_dal.py) | `training_plans` → `training_plan_weeks` → `training_plan_workouts` retain targets, metadata, baselines and traces. Keep `plan_readiness_adjustments` for prior decisions. Exact-owner traces can read inactive plans. Profile-scoped SQL previews return no rows behind a fence. Single-argument legacy functions cannot establish ownership. |
| [Strength archive](../../pete_e/infrastructure/strength_programme_repository.py) | Keep `strength_programme_episodes`, `strength_episode_stages`, `strength_slot_assignments` and their original plan links, statuses and transitions. Cancellation does not certify completion. |
| Strength evidence and [completion](../strength_completion_contracts.md) | Keep `strength_test_result`, `training_max`, `wger_strength_assessments`, `wger_strength_assessment_inputs`, `strength_evidence_quarantine` and linked Wger evidence. Preserve `strength_completion_reports` and `strength_completion_current` for reviewed corrections. `strength_difficulty_grants` and `strength_difficulty_current` are historical. |
| Equipment, exercise catalogue and rest policy | Keep shared `wger_exercise`, `exercise_performance_metadata`, `profile_equipment` and `profile_rest_policy` for their existing consumers. Preserve historical `assistance_pool`, `core_pool`, `exercise_programming_metadata` and `exercise_difficulty_unlock_state`. No new planner seeds. |
| Jobs, delivery and legacy exports | Retain `profile_command_targets`, `profile_command_messages`, `profile_command_deliveries`, `application_jobs`, `application_operation_locks` and the `wger_export_*` journals under existing policies. A target's original plan link records history. Review job outcomes and recipient receipts separately. |

No physical cleanup is authorised. Preserve foreign keys, migration checksums,
backup and recovery procedures. A currently unavailable measurement stays
unknown. Never fill it from an unrelated profile or a stale prescription.
