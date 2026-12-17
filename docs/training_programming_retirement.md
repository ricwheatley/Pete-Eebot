# Retire Pete's training programming engine

Delivery plan · audit baseline `439802f` · 17 December 2026

**[R4C](training_retirement_handoffs/R4C.md) is under review in #205.** [R4B](training_retirement_handoffs/R4B.md) merged in #204. R4A merged in #203. R3 merged in #202. R2 merged in #201 and R1 in #200. Check the running release separately. R0 merged in #198 and #199. The owner reported matching checks and outstanding job failures. PR #196 already removed
Pete prescriptions from Holly's JEFIT-managed coaching reports. Recheck the
current branch and merged PRs before starting.

[Sprint status](training_retirement_handoffs/README.md) ·
[R0 brief](training_retirement_handoffs/R0.md) ·
[Copy the next cloud prompt](training_retirement_handoffs/next_prompt.md)

JEFIT owns prescriptions, periodisation, progression and any deload. The
owner's programme follows a fixed four-week cycle. A future week's targets
can change in JEFIT. Pete must never recommend a deload, interpret week four
as one by default or change the programme for a JEFIT-managed profile.
See the [R0 handoff boundary](training_retirement_handoffs/R0_inventory.md#jefit-adaptive-plan-handoff).
Pete retains evidence, historical
comparisons, load, readiness, nutrition and recovery analysis. Holly interprets
that evidence. A stale or missing routine leaves the schedule unknown. Only
explicit rest or a confirmed dated session can determine that day's plan.
Never reconstruct dates from list order or reactivate Pete on provider failure.

## Working from a phone

Work against the GitHub repository with synthetic data and disposable PostgreSQL.
Assume no SSH, production credentials, local worktrees or access to live health
data. Check available tools each session. Never put private reports or tokens in
issues, tests or PRs. Keep the existing owner-only Site and read-only JEFIT grant.

Each sprint is a milestone. Split large changes into independently releasable
PRs. Start from updated main. Include the tests, docs and a short handoff in
each PR. Give the owner a phone-readable summary of what changes, evidence,
risk and rollback. Merge when authorised and checks pass. Main starts the
production deployment. Check the actual release separately from CI.

The existing [deploy script](../pete_e/resources/deploy.sh) runs schema preflight,
local backup, upgrade, verification, cron installation, restart and readiness.
Use those paths. Never require a manual database edit or crontab change.
If a deploy fails before Pete can process another webhook, record the failed
stage and defer server recovery to a session with access. Do not assume a
Git revert restores database state or a stopped service.

## R0 · Establish evidence and remote release checks

- Map every live entry point to plan reads, writes, retries, messages, schema
  dependencies and historical reports. Include independent scripts, console,
  API, CLI, Telegram, maintenance jobs and rollback paths. Check for profiles
  still relying on Pete before retiring features globally.
- Use synthetic switched, unswitched and rolled-back profiles. Include an old
  active block with three runs and one JEFIT run, unknown dates, moved sessions,
  stale data, explicit rest, a Sunday and the end of a four-week block.
- Verify an owner can establish deployed revision, readiness, scheduled work,
  backup outcome and recent job outcomes remotely. Reuse Telegram and existing
  console evidence. Fill gaps with a restricted read-only diagnostic if needed.
  Public readiness alone cannot identify the running release.
- Exit when a cloud session can reproduce the conflicts and has a phone-based
  verification and recovery checklist. Record any access gaps explicitly.

## R1 · Stop serving legacy prescriptions

- Audit plan day/week APIs, console, trainer context, exports, previews,
  notifications and both Holly reports. Start at `PostgresDal._preview_rows`,
  `PlanService`, `PlanReadModel` and `Orchestrator._build_trainer_context`.
  Remove the cardio exception for switched profiles. Use the same dated JEFIT
  calendar as the reports, respecting moves, substitutions and effective dates.
- Retain explicit, profile-scoped historical reads. Keep response contracts
  compatible. Coordinate any future schema change with the private Site worker.
  Retire the legacy Pete deload decision from JEFIT coaching. Keep existing
  clients compatible until the field can be removed. Do not recreate the
  decision with a nullable flag or a prompt.
- Exit when no current view can invent a Pete workout, pace, block or deload,
  including with JEFIT offline. Test all seven dates and both sides of cutover.

## R2 · Retire programming commands and scheduling dependencies

- Remove obsolete controls and reject retired commands consistently at every
  entry point, including saved retries. Cover lets-begin, plan generation,
  strength assessment, adjustment, replacement and manual calibration.
- Remove active-plan selection and change checks from unrelated daily, sync
  and messaging jobs. Preserve profile, source, recipient and retry checks.
  Inspect both command preparation and execution.
- Separate Sunday calibration from reporting. Remove redundant scheduling
  through the cron generator. Preserve existing report times and delivery
  channels unless the owner requests an independent change.
- Exit when a simulated Sunday, month boundary, startup, provider outage and
  command replay produce no programming writes or duplicate sends. A historical
  plan change must no longer break a daily report.

## R3 · Retire active state without losing history

- Add a versioned, repeatable migration or existing supported maintenance path.
  Scope by verified ownership and cutover. Never hard-code production IDs.
  Preserve former active flags and provenance for reconciliation. Treat global
  cycle records and ambiguous ownership separately. Do not infer an owner.
- Verify scheduled jobs and queued retries are independent first. Preserve
  workout rows, plan weeks, targets, assessments, training maxima, approvals
  and recorded history. Keep necessary historical foreign keys intact.
- Exit when migrated profiles have no active Pete plan, running twice is safe,
  history counts reconcile and other profiles are unchanged. Test previous
  release compatibility and forward repair on a disposable restored database.

## R4 · Remove the engine in small PRs

- **R4A** Remove test-week and strength programme orchestration, episode transitions,
   training-max updates, block creation and automatic rollover.
- **R4B** Remove routine assembly, exercise selection, running prescriptions,
   programmed deloads, weekly calibration and automatic load changes.
- **R4C** Remove remaining live dependencies, unused flags, registrations, templates,
   command aliases and obsolete tests. Keep regression coverage for retirement.

Check call sites before each deletion. Extract shared analytics first. Keep
observed running and strength trends, load safeguards, safety checks, historical
explanations and scoped data access. Do not rewrite applied migrations. If any
profile still uses programming, resolve that dependency before global removal.
Exit when production entry points no longer construct or invoke the engine.

## R5 · Verify production and close out

- Check the deployed revision, readiness, feeds, one normal daily report, the
  next Sunday and a block boundary. Exercise time boundaries in CI immediately.
  Record live events as pending until observed. Do not force notifications.
- Verify Holly's state, morning and weekly reads where available. Confirm the
  approved schedule, no legacy targets, dated recovery evidence, retained
  historical access and no new plans or cycle changes. If the routine has
  changed, compare with the current approved revision.
- Document remaining compatibility fields, historical tables and their owners.
  Keep physical deletion and destructive schema cleanup outside this project.

## Handoff for each PR

Record sprint, PR, commit, changed behaviour, checks run, rollback limits,
pending production checks and the next small task. Distinguish tested, merged,
deployed and verified. Leave no dependence on a previous chat's memory.

Update the [handoff index](training_retirement_handoffs/README.md) and
[next prompt](training_retirement_handoffs/next_prompt.md) in the same PR.
