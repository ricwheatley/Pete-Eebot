# Pete Eebôt repository reconciliation

14 December 2026 · [GitHub repository](https://github.com/ricwheatley/Pete-Eebot) · [Review PR #189](https://github.com/ricwheatley/Pete-Eebot/pull/189)

## Executive summary

Local `main` started at `42fd677`, 36 commits behind GitHub. It now matches `9edf253` (#188). The fast-forward brought in the JEFIT development series and CI repairs. No compatible feature was waiting on another branch. **Do not deploy the unchanged main over the running installation.** It lacks a production fix for PostgreSQL 42P07. The tested replacement is in draft #189, commit `62af841`. Pushing main invokes a production webhook, so release approval is still required.

The original checkout was the only worktree. There were no staged changes, ordinary untracked files or stashes. One local addition to `.env.sample` conflicted with upstream guidance to keep JEFIT tokens out of environment files. It was preserved privately in a new local stash and excluded from this public change. Ignored environment files, builds, caches, logs, local tools and backups stayed local. Both starting tips have local recovery refs under `refs/recovery`. No history, branch or stash was removed. No applicable AGENTS.md was found. CONTRIBUTING, dependency, testing, schema, deployment and provider guidance informed this review.

## Branch reconciliation

Counts are commits ahead/behind `9edf253`. Unprefixed names are local. Dates are last non-merge activity, using the implementation parent on delivery handoffs where applicable. The review branch count describes its code commit before this report. “Included” means exact ancestry with no outstanding migration or configuration change from that tip. Tests for those branches are the integrated suite below. Historical environments were not individually rebuilt. No branch is being recommended for removal.

| Branch | Purpose | Status | Unique work | Action taken | Remaining work | Ahead/behind | Activity |
|---|---|---|---|---|---|---:|---|
| main, origin/main | Release | Complete and merged | None | Fast-forwarded local | Hold release | 0/0 | 2026-12-14 #188 |
| `bugfix/auth-login-form-validation` | Form login validation | Complete and merged | None | Included | — | 0/97 | 2026-08-23 31e81d6 |
| `coaching-architecture-migration` | Coaching services and credential handling | Complete and merged | None | Included | — | 0/78 | 2026-08-30 bb1fe72 |
| `codex/audit-workflows-for-apple,-withings,-wger` | Provider workflow audit | Superseded | None | Included | Use current jobs | 0/1103 | 2025-09-03 1f83e8e |
| `codex/create-and-update-runbook-for-web-ui` | Console operations runbook | Complete and merged | None | Included | — | 0/179 | 2026-05-15 f034016 |
| `codex/stage-1-plan-generation-context` | Plan input context | Complete and merged | None | Included | — | 0/77 | 2026-08-30 f5fd835 |
| `codex/stage-10-profile-health-planning-context` | Profile health inputs | Complete and merged | None | Included | — | 0/66 | 2026-09-05 852af18 |
| `codex/stage-11-profile-running-planning-context` | Running context through retained commands | Complete and merged | None | Included | — | 0/54 | 2026-12-13 d936cbc |
| `codex/stage-2-profile-running-goal` | Running goals and forced package reinstall | Complete and merged | None | Included | — | 0/74 | 2026-09-01 5ef0ef6 |
| `codex/stage-3-strength-episode-lifecycle` | Strength episode lifecycle | Complete and merged | None | Included | — | 0/73 | 2026-09-02 a0f6052 |
| `codex/stage-4-profile-strength-evidence` | Owned assessment evidence | Complete and merged | None | Included | — | 0/72 | 2026-09-02 20d2a20 |
| `codex/stage-5-profile-training-plans` | Profile plan ownership | Complete and merged | None | Included | — | 0/71 | 2026-09-03 a8dc71a |
| `codex/stage-6-authorize-plan-id-reads` | Plan trace authorization | Complete and merged | None | Included | — | 0/70 | 2026-09-03 b52cc78 |
| `codex/stage-7-profile-nutrition-logs` | Nutrition ownership | Complete and merged | None | Included | — | 0/69 | 2026-09-04 fe6aae5 |
| `codex/stage-8-profile-nutrition-messaging` | Nutrition delivery | Complete and merged | None | Included | — | 0/68 | 2026-09-05 d90ff49 |
| `codex/stage-9-profile-health-messaging` | Health messaging | Complete and merged | None | Included | — | 0/67 | 2026-09-05 c882a17 |
| `codex/strengthen-dataaccesslayer-interface` | DAL contract | Complete and merged | None | Included | — | 0/479 | 2025-10-07 16ebf06 |
| `codex/update-sync_wger_logs.py-for-daily-workout-sync` | Early Wger sync | Superseded | None | Included | Use current jobs | 0/1099 | 2025-09-04 e075c76 |
| `plan-proposal/17501313561` | Generated Wger plan | Obsolete | Plan and state JSON | Kept local | No code | 1/1089 | 2025-09-05 a43948b |
| `poc_archive` | Prototype progression and recovery | Obsolete | Prototype, bytecode and logs | Kept local | Do not port | 3/897 | 2025-09-12 8cd2649 |
| `remediation/normal-workflow-failures` | Plan generation and retry fixes | Complete and merged | None | Included | — | 0/115 | 2026-08-20 e84a401 |
| `remediation/p0-secret-history` | Secret scanning safeguards | Complete and merged | None | Included | — | 0/117 | 2026-08-20 4d723fa |
| `origin/codex/investigate-sunday-cron-job-errors` | Sunday rollover and Wger import (#187) | Superseded | Alternate importer and calibration order | Reviewed, kept | See rollover below | 1/97 | 2026-08-23 49dd682 |
| `origin/codex/step-16-baseline` | Retained command authority and delivery | Complete and merged | None | Included | — | 0/54 | 2026-12-13 d936cbc |
| `origin/codex/step-17a` | Versioned observation windows | Complete and merged | None | Included | — | 0/53 | 2026-12-13 5b0c4f8 |
| `origin/delivery/17b` | Final prescriptions and previews | Complete and merged | None | Included | — | 0/51 | 2026-12-13 32e475b |
| `origin/delivery/18` | Legacy isolation | Complete and merged | None | Included | — | 0/49 | 2026-12-13 1589748 |
| `origin/delivery/J01` | Offline REST contract | Complete and merged | None | Included | — | 0/32 | 2026-12-13 79405e1 |
| `origin/delivery/J02` | Connection binding | Complete and merged | None | Included | — | 0/30 | 2026-12-13 ac99fdc |
| `origin/delivery/J03` | Immutable evidence | Complete and merged | None | Included | — | 0/28 | 2026-12-13 1dcc3d5 |
| `origin/delivery/J04` | Window reconciliation | Complete and merged | None | Included | — | 0/26 | 2026-12-13 16eab38 |
| `origin/delivery/J05` | Scoped workout context | Complete and merged | None | Included | — | 0/24 | 2026-12-13 33782f9 |
| `origin/delivery/J06` | Switch and rollback fences | Complete and merged | None | Included | — | 0/22 | 2026-12-13 acc58bd |
| `origin/delivery/J06-continuation` | Restore and lease checks | Complete and merged | None | Included | — | 0/20 | 2026-12-14 21816db |
| `origin/delivery/J06-verification` | Bounded verification | Complete and merged | None | Included | — | 0/18 | 2026-12-14 8f44e08 |
| `origin/delivery/J06A` | Readiness gates | Complete and merged | None | Included | — | 0/10 | 2026-12-14 646407a |
| `origin/delivery/J06B` | Grant limits and reporting | Complete and merged | None | Included | — | 0/8 | 2026-12-14 9113998 |
| `origin/delivery/J06C` | Capture deadlines and freeze | Complete and merged | None | Included | — | 0/6 | 2026-12-14 95f42e9 |
| `origin/delivery/J06D` | Daily opt-in and saved activity | Complete and merged | None | Included | — | 0/4 | 2026-12-14 bd4e1b5 |
| `origin/delivery/J06L` | Operator trial | Complete and merged | None | Included | — | 0/14 | 2026-12-14 185461a |
| `origin/delivery/J06L-compat` | Child ownership compatibility | Complete and merged | None | Included | — | 0/12 | 2026-12-14 b1a1488 |
| `origin/delivery/J06T` | Trial accounting | Complete and merged | None | Included | — | 0/16 | 2026-12-14 9fa2ae5 |
| `origin/delivery/W03` | Equipment rounding | Complete and merged | None | Included | — | 0/47 | 2026-12-13 c4f176b |
| `origin/delivery/W04` | Performance targets | Complete and merged | None | Included | — | 0/45 | 2026-12-13 3108cbe |
| `origin/delivery/W05` | Rest prescriptions | Complete and merged | None | Included | — | 0/43 | 2026-12-13 e374742 |
| `origin/delivery/W06` | Export recovery and replay | Complete and merged | None | Included | — | 0/41 | 2026-12-13 7ca1f44 |
| `origin/delivery/jefit-plan` | JEFIT stages and scope | Complete and merged | None | Included | — | 0/34 | 2026-12-13 ddbae58 |
| `origin/fix/j06d-ci` | Upgrade ledger, dependencies, CLI assertions | Complete and merged | None | Included | — | 0/1 | 2026-12-14 ad8b55c |
| `codex/replace-dict-based-plans-with-domain-entities` (#111) | Plan entities | Superseded | Head unavailable | Checked #114 | Exact diff unavailable | Unknown | Closed 2025-10-11 |
| `fix/repeatable-daily-summary` (local and origin) | Atomic refresh | Complete but not yet merged | Revision 50, tests and guide | Draft #189 | Release approval | 1/0 at code review | 2026-12-14 62af841 |

### Historical branches and potential lost work

GitHub listed 188 earlier PRs, 186 merged and two closed without merge, with no open issues or open PRs at intake. All advertised PR heads (#185–188) were fetched. Older deleted heads have limited evidence. Main has 183 numbered merge subjects and squash commits `f049b8a` (#185) and `4a4732a` (#186). #112 merged into the branch for #110. Its cached validation intent survives in `application/services.py`, which retargets an unapplied or mismatched decision to the exported week. No additional pending tip emerged from merged PR history.

- #111 returned no Git ref and HTTP 422 for its diff. Replacement #114 (`df2ba52`) added Plan, Week, mapping and domain validation with tests. Raw rows are still normalized at boundaries. Exact patch equivalence cannot be established.
- #187 was closed as a draft. Its ten-file change writes sets through a global DAL and defers applying readiness until export. All eight tests in its three changed test modules passed on the archived branch with current dependencies. Main restored ingestion in `46a1b9c` and now tracks ownership, omissions and exercise metadata. `validation_service.py` skips incomplete adjustment identities, `services.py` retargets on export, and `test_strength_test_service.py` covers missing maxima. Replacing this with the old importer would bypass evidence controls. Retain a follow-up for the combined short-block rollover case. No pending schema or configuration in the draft.
- The four commits unique to local branches are a two-file proposal and three prototype commits. The old validation code contains invalid Python (`global_back off`), and progression depends on the retired core package. No tests or migrations came with these changes. Neither generated artifacts nor logs were republished. No confirmed lost feature was identified within the available evidence.

## Changes incorporated into main

| Change | Reason and evidence | Verification and implications |
|---|---|---|
| Local fast-forward from `42fd677` through `9edf253` | Retrieved J01–J06D, including `ac99fdc` binding, `1dcc3d5` evidence, `acc58bd` switch safeguards and `bd4e1b5` daily policy | Seven ledger additions through revision 49. Account authorization, activation and timers remain separate. See integration and artifact results below. |
| #188 (`5954a9c`, `b340175`, `ad8b55c`) | Corrected retained-ledger expectations, dependency and tooling pins, styling and timezone-sensitive assertions | Existing [main CI](https://github.com/ricwheatley/Pete-Eebot/actions/runs/49312407748) passed after earlier failures. Use uv 0.13.4. |

**Pending in #189.** `62af841` adds `20261221_repeat_summary.sql` and updates the manifest, schema probe, reset compatibility list, packaging assertions, retained upgrades and schema guide. It preserves prior checksums and replaces the effective April function with the same calculation plus `DROP TABLE IF EXISTS pg_temp.tmp_daily_summary` before temporary table creation. Both `refresh_daily_summary_range` and `refresh_daily_summary` benefit. The latter keeps its transaction, advisory lock and intervening body-age calculation. No intermediate transaction commits, persistent table drops, profile writes or new settings are required by the function change.

## Outstanding feature development

Estimates are engineering days for one developer, excluding waiting for access or provider decisions. File paths are relative to `pete_e/` unless otherwise noted. Status describes the stated scope, not live operation.

| Feature | Current implementation | Missing functionality | Relevant branch | Relevant files | Priority | Estimated effort | Recommended next action |
|---|---|---|---|---|---|---|---|
| Summary refresh | Complete but not yet merged · tested revision 50 | Safe release | #189 | `migrations/20261221_repeat_summary.sql`, `infrastructure/postgres_dal.py` | P0 | 0.5–1 | Follow release checks below |
| Deployment and drift | Defect requiring correction · exact SHA, forced install | Reset can erase hotfixes before backup, shared runtime changes before upgrade | main | `resources/deploy-wrapper.sh`, `resources/deploy.sh` | P0 | 1–2 | Check both copies before reset and stage a separate environment |
| Restore | Partially implemented · database dump, environment and legacy tokens, optional encrypted upload | Backup script omits UUID credential directory, full restore unverified | main | `../scripts/backup_db.sh`, `application/provider_connections.py` | P0 | 1–2 | Verify independent protected backup and matched restore before release |
| Personal settings | Partially implemented · profile resolution and ownership | No general profile editor for goals, timezone and personal inputs | main | `api_routes/web.py`, `application/profile_service.py` | P1 | 2–4 | Add one owner form with validation and existing authorization |
| Account management | Partially implemented · CLI bind, rotate, reconnect, disconnect and ingest | No unified web setup or safe status view | main | `cli/connections.py`, `infrastructure/connection_credentials.py` | P1 | 3–5 | Start with redacted status and reconnect flow |
| Dropbox and Apple Health | Partially implemented · refresh credentials, folder bindings, parser, grouped watermark and replay | Folder picker and controlled backfill before checkpoint | main | `infrastructure/apple_dropbox_client.py`, `infrastructure/apple_ingest_coordinator.py`, `infrastructure/apple_health_ingestor.py` | P1 | 2–4 | Preview bounded historical replay and prove interrupted retries preserve watermark |
| Withings | Complete and merged · OAuth helper, token refresh, protected writes, scoped ingestion | Repeat refresh after expiry unverified here | main | `infrastructure/withings_client.py`, `infrastructure/withings_oauth_helper.py` | P2 | 1 | Rehearse expiry and recovery with synthetic tokens |
| JEFIT daily reads | Implemented but unverified · grant, limits, stop controls, positive saved activity | No proof of current daily activation, exhaustive coverage, exercise names or programming | delivery/J06D | `cli/jefit_daily.py`, `infrastructure/jefit_readiness.py`, `../docs/jefit_handoffs/J06D.md` | P1 | 1–2 | Review existing evidence and opt-in separately. Do not infer a save from silence |
| Wger transition | Blocked · export, reconciliation, assessments and source fence exist | No verified cutover or retirement. Fence suppresses Wger execution and strength programming | delivery/W06, delivery/J06 | `domain/workout_switch.py`, `infrastructure/wger_evidence_repository.py` | P1 | 2–4 | Verify restore and assessment continuity before a separate cutover decision |
| Generation and progression | Complete and merged · owned plans, equipment, rest and readiness | Combined Sunday rollover assurance | main, #187 | `application/services.py`, `application/workflows/weekly_calibration.py`, `domain/progression.py` | P2 | 1 | Test one-week assessment ending Sunday, missing maxima and exactly one adjustment |
| Historical maxima | Partially implemented · legacy and verified reads coexist | No provenance-preserving unified history view | main | `infrastructure/postgres_dal.py`, `infrastructure/wger_evidence_repository.py` | P2 | 1–2 | Label legacy history separately from eligible programming evidence |
| Metrics and dashboards | Partially implemented · trends and scoped health readers | Shared calculated history and ambiguous mixed-source totals | main | `api_routes/metrics.py`, `application/profile_health.py`, `migrations/00000000_initial_schema.sql` | P2 | 3–6 | Compare owned inputs with summaries on synthetic overlapping dates |
| Nutrition | Complete and merged · scoped logging, edits, summaries and messages | Longer-range reconciliation unverified | main | `api_routes/nutrition.py`, `templates/console/nutrition.html` | P2 | 1 | Compare web and message totals around local midnight |
| Scheduling and Telegram | Implemented but unverified · profile-local dispatch, recipient binding, retries, listener | Live assignments, due times and delivery receipts not examined | main | `cli/profile_jobs.py`, `resources/pete_crontab.csv`, `application/telegram_listener.py` | P1 | 1 | Trace synthetic targets through retries without sending |
| Coaching and reports | Implemented but unverified · weekday sync then morning report, Sunday review and plan | Live receipt and weekend policy unverified | main | `application/morning_report.py`, `application/profile_command_dispatch.py`, `cli/profile_jobs.py` | P2 | 1–2 | Verify one delivery per period with synthetic recipients |
| Console and security | Complete and merged · jobs, logs, history, admin, MFA, CSRF and roles | Host settings and recovery unverified | main | `api_routes/auth.py`, `api_routes/web.py`, `templates/console/security.html` | P2 | 1 | Rehearse owner recovery and review session settings privately |
| Developer portability | Defect requiring correction · Linux operator controls | Windows collection imports POSIX-only resource module | delivery/J06L | `cli/jefit_trial.py` | P3 | 1 | Isolate POSIX entry point with fail-closed behavior and platform tests |

### Calculation and ownership review

Revision 49 deliberately keeps legacy aggregates global. Revision 50 changes temporary-table lifetime only. The initial schema declares date-only primary keys for `daily_summary` and `body_age_daily` and reads shared dates in `sp_get_daily_metric_overview`. The effective refresh reads Withings, Apple metrics, heart rate, sleep, body age and Wger logs without an explicit owner restriction. `sp_upsert_body_age` still takes a date and birth date. The September health migration documents why authorized readers compose owned inputs separately. A single owner limits the exposure but legacy rows can still affect totals. Compare results before considering new keys or backfills.

`20260903_profile_scope_training_plans.sql` and the DAL retain null-owner selectors alongside explicit and effective profile readers. `get_latest_training_maxes` selects legacy rows. `latest_training_max_rows` joins a same-profile Wger assessment and checks connection and evidence freshness. Moving historical AMRAP results into the verified lane would hide them. Preserve the deliberately unassigned plan, tests and maxima. Never manufacture assessment links. The reported ownership transfer and active weekly read were treated as prior operator evidence. No live data, identifiers or migration counts are reproduced here.

## Recommended development backlog

1. **P0 — Integrity and recovery.** Confirm a matched recoverable backup including the connection store, then rehearse the exact revision 49 → 50 upgrade and rollback on a disposable restore. Protect the checkout and installed package from drift loss. Obtain explicit release authorization before merging.
2. **P1 — Core operations.** Check scheduled targeting and delivery without sending, then build owner settings, redacted account management and a resumable historical import. Keep Wger until independent JEFIT consent, coverage, rollback and training evidence decisions are complete. A connection alone does not enable daily reads.
3. **P2 — Reporting and progression.** Compare profile and legacy summaries, then reconcile dashboard and nutrition history. Add explicit historical labels and the combined rollover regression. Check token expiry, MFA recovery and report behavior with provider fakes.
4. **P3 — Maintenance.** Isolate Linux-only operator imports, set explicit pool opening behavior, align stale cron examples in the runtime guide with the bundled CSV and review old VO₂/HRV calculation TODOs against the effective function. Leave relaxed planner spacing off by default. Treat the abstract DAL exceptions as capability checks where the concrete implementation exists.

## Production reconciliation

Read-only SSH inspection found the release checkout at `9edf253`. The only tracked difference was a two-line insertion in the DAL, one scoped DROP and one comment or blank line. The installed Python 3.12 DAL and release DAL were byte-identical. Comparison against Git blobs found no other mismatch across 210 Python files, 49 SQL files, the packaged manifest and 20 packaged web/resource assets. No additional ordinary untracked files or ignored Python, SQL or shell files in the checked source directories were found. The external wrapper and dispatcher hashes matched their repository copies. This does not certify other host files, service overrides, production configuration, provider state or the live database ledger. No production secrets were accessed. No production-only fix was merged.

### Release boundary and protection procedure

- The two tracked Actions workflows test and scan. Pages publication is separate. GitHub has an active push webhook. The last main delivery returned 200 and the review branch delivery returned 422. The application verifies signed pushes and restricts deployment to `refs/heads/main` (#186). A direct push, merge or documentation-only update to main can initiate deployment without waiting for CI. Main was reported unprotected.
- `application/github_deploy_webhook.py` coordinates dispatch to the systemd worker, `deployment_worker.py` invokes the configured script, and the external wrapper fetches and checks the exact SHA against main. It resets the checkout and cleans ignored files before starting the tracked script. The latter also supports its own Git update path. Neither path preserves uncommitted hotfixes.
- `resources/deploy.sh` uses the shared virtual environment, pinned uv, `sync --frozen --no-dev --no-editable --reinstall-package pete-e` (see `5ef0ef6`), then dependency checking, schema preflight, backup by default, upgrade and verification. It activates cron, sends a notification and restarts the service. These actions were not invoked. The shared environment file and database sit outside the cleaned tree. The connection store defaults to the service account’s configuration directory and is configurable. Check that all overrides are external. The standard backup includes the environment and legacy token file but does not enumerate connection UUID files. Independent protection is unknown.
- **Before any main update**, record the release SHA, run `git diff --name-status HEAD` and inventory untracked and ignored source paths. Compare SHA-256 for the release and installed package against the deployed commit’s wheel contents, including SQL, manifest, templates and static files. Check the external dispatcher and wrapper against their tracked sources. Report paths only. Stop on unknown differences, preserve reviewed source changes privately outside the checkout and port them to a tested PR. Exclude credentials, logs and user data. The current DAL diff is the known exception only after the replacement has been verified. This is a manual gate until an external pre-reset check is installed.
- **Before release**, verify protected backups, owner permissions and rollback in isolation. Coordinate a maintenance window because reinstall precedes migration. If the upgrade fails, new processes could see an unpatched DAL on revision 49. Keep the working hotfix available until revision 50 is verified. After an authorized release compare the installed package to the target artifact from outside the checkout, confirm schema status and probe, and verify application readiness before resuming jobs. Never roll a binary back across an incompatible ledger without a matched recovery plan.

## Final verification

| Check | Result |
|---|---|
| Primary checkout | `main`, clean after fast-forward. Local-only sample change stashed. Ignored files retained. |
| Local main | `9edf253a35482db0b5e13b24cd3db5f6468d4eb7` |
| GitHub main and origin/main | `9edf253a35482db0b5e13b24cd3db5f6468d4eb7` · equal, 0 ahead and 0 behind |
| Candidate | `62af841e5fd926faf78b1c510702050caf5f0f14` plus this report. [Code CI](https://github.com/ricwheatley/Pete-Eebot/actions/runs/49387635150) and secret scans passed. Check [latest PR status](https://github.com/ricwheatley/Pete-Eebot/pull/189/checks) before release. |
| Local Linux, Python 3.12, PostgreSQL 15 | Clean tracked archive, frozen non-editable install and full pytest with PostgreSQL enabled. **2,700 passed, 0 failed, 1 skipped**, four psycopg pool deprecation warnings. |
| GitHub Linux | Python 3.11 and 3.13 each passed 1,781 unit tests with one skip and 603 framework contracts. Coverage checks passed. PostgreSQL 15 passed 16 schema lifecycle and 299 other integration tests. One artifact test passed, including sdist, wheel, installed startup and API smoke checks. Zero failures. Do not add repeated runs to the local total. |
| Migration evidence | Empty, previous release, retained data, legacy adoption, failed upgrade rollback and rerun tested. Separate native PostgreSQL 17 regression passed. Real DAL raised 42P07 on revision 49, rolled back, then refreshed two dates after upgrade while preserving a public table with the same name. |
| Windows | Standalone regression passed. Full collection blocked by two existing `resource` import errors in JEFIT operator tests. Full Linux run used unchanged tests. |
| Tooling | Lock check, pip check, dependency audit, Ruff lint, scoped format (59 files), mypy (18 files), policy fixtures and redacted Gitleaks passed. Local package has no public audit record. |
| Runtime installation | Fresh Python 3.11 production-style install from main had revision 49. Same-version forced reinstall from the candidate updated the installed runner and manifest to revision 50 and included the new SQL. Both 43-package environments passed uv consistency checks. |
| Remaining work | Keep #189 pending release approval. Keep #187 and both local historical branches for reference. No live imports, messages, schedule changes, deployment or ownership updates were performed. |
