# Testing with real dependencies

## W06 integrated coverage

Run the disposable PostgreSQL lane below, or use
`python -m pytest -q --run-postgres tests/integration/test_w06_contract.py`
with the same guarded test URL for the two new scenarios. Keep the earlier
lanes. File names below are under `tests/integration` unless qualified.

| Boundary | Retained evidence |
| --- | --- |
| API v2 and reviewed UUID rules | `tests/infrastructure/test_wger_payload_outcome_contract.py`, `test_exercise_performance_integration.py` and domain validation cover wire fixtures, unknown seeds, metadata and omissions. |
| Authority and coordination | `test_profile_commands_integration.py`, `test_provider_connections_integration.py` and `test_compatibility_retirement.py` cover assignments, retained calendars, recipients, receipts, worker locks, credential rotation, leases and legacy isolation. |
| Selection and actual prescription | `test_coordinator_prescriptions.py` exercises snapshot cutoffs, sparse/stale inputs, required work, set changes, run intensity and previews with synthetic maxima. `test_equipment_integration.py` checks overlapping inventories, calculated 33 kg to 32.5 kg and incompatible replay. |
| Performance and rest | `test_w04_performance.py` and `test_w05_rest.py` cover generation, 30/60 seconds, zero versus unknown load, separate sides, warm-ups, overrides, adjusted output, changed settings and retained upgrades. |
| Remote identity and recovery | `test_wger_exports_integration.py` and `test_wger_evidence_integration.py` cover overlapping IDs, UUID drift, ambiguous creates, pointer recovery, moved logs, omissions, partial pages and scoped reconciliation. |
| Evidence consumers | `test_scoped_strength_facts_integration.py` and `test_strength_completion_integration.py` cover freshness, revision changes, unknown volume, report corrections, grants and reassessment. |

[W06](refactor_handoffs/W06.md) joins the adjusted console preview to
replacement recovery and checks prescribed side across publication and import
replay. PostgreSQL runs the real runner, repositories and locks. The transport
extends `tests/wger_export_support.py` with authored unit and log responses.
It records requests and returns raw objects. It does not compute a routine,
authenticate an account or exercise a Wger server or client UI.

## Earlier coverage

W05 adds `tests/domain/test_rest_policy.py` and guarded
`tests/integration/test_w05_rest.py`. Run the lanes below with the extended
equipment and W04 suites for generation, owner changes and synthetic readback.

W04 adds `tests/domain/test_performance_targets.py` and the guarded
`tests/integration/test_w04_performance.py`. The latter uses synthetic unit
catalogs, readback failures, exact retries and imported logs with real PostgreSQL.
Run both lanes below. See [W04](refactor_handoffs/W04.md) for limits.

Pete-Eebot's tests always import the installed FastAPI, Starlette, Pydantic,
Pydantic Settings, Typer, Click, Tenacity, requests, Dropbox, psycopg, and Rich
packages. `tests/conftest.py` isolates settings from the repository `.env` and
supplies non-production defaults, but it does not manufacture dependency
modules.

## Install the locked dependency set

`pyproject.toml` is the only hand-edited dependency input. CI uses its declared
Python matrix and uv 0.13.4 to install the exact development graph from
`uv.lock`:

```bash
uv lock --check
uv sync --frozen --no-editable
.venv/bin/python -m pip check
.venv/bin/python -m pip_audit --local --skip-editable
```

Python 3.11 through 3.13 are supported by project metadata. CI runs the unit and
contract lanes on 3.11 and 3.13; production and the PostgreSQL/artifact jobs use
3.11. The universal lock preserves Python and OS markers across that range.

Pytest uses strict marker validation. Tests without an explicit external lane
marker are classified as `unit` during collection.

## Lanes

### Unit

```bash
python -m pytest -q -m unit
```

This is the fast domain/application lane. Network providers, clocks,
repositories, pools, and similar boundaries may be replaced only at local,
application-owned ports. Installed third-party packages are still imported.

### Real-framework contracts

```bash
python -m pytest -q -m contract
```

This lane covers real ASGI request parsing and response serialization, FastAPI
validation, Typer/Click parsing and help rendering, Pydantic Settings loading
from temporary env files, real Tenacity retries with zero delay, psycopg import
origins, and the dependency import guard. Morning-report browser operations are
covered through the installed FastAPI/Starlette stack in
`tests/test_morning_report_fastapi_contract.py`, including sessions, cookies,
CSRF, RBAC, validation, middleware, job callbacks, audit, IDs, and error
serialization.

Generic message preview/resend has the same installed-framework coverage in
`tests/test_message_preview_fastapi_contract.py`, including deferred preview
callbacks and the exact durable `pete message --<type> --send` subprocess.

Run `python -m pytest -q tests/infrastructure/test_jefit_rest_contract.py`
for the [J01 offline contract](jefit_rest_contract_v1.md). Keep the JSON in
`tests/fixtures/jefit` synthetic. These examples test local decisions only.
Do not refresh from an account or treat passing tests as provider evidence.

Wger's offline payload/outcome characterization is in
`tests/infrastructure/test_wger_payload_outcome_contract.py`, using authored
fixtures in `tests/fixtures/wger` and the checked-in OpenAPI snapshot. It runs
real local client/service/DAL methods with replaced application-owned HTTP/SQL
ports. These contracts do not certify live provider acceptance, computed
prescriptions, account ownership or PostgreSQL constraints. See
[the W01 evidence baseline](wger_payload_outcome_contracts.md) before updating
fixtures; never refresh them from configured live credentials.

W02 canonical rules/target validation are covered in
`tests/domain/test_exercise_performance.py`. Omission coverage in
`tests/infrastructure/test_wger_performance_omissions.py` preserves the W01 wire
fixtures while distinguishing unsupported/missing rows from an empty repetition
window. `tests/integration/test_exercise_performance_integration.py` proves
retained-data upgrade, UUID lookup, metadata constraints and repeatable seeding
with real PostgreSQL. These checks do not implement or certify timed/side export
or durable source-owned omission evidence; see
[the performance contract](exercise_performance_contracts.md).

13a's offline identity/credential/authority contracts are in
`tests/application/test_provider_connections.py`. Real source transition, retained
upgrade, constraints, overlapping health ingestion, lifecycle/default changes,
credential refresh concurrency and source retry/checkpoint cases are in
`tests/integration/test_provider_connections_integration.py`. Use the guarded
PostgreSQL lane below; provider HTTP/SDK boundaries remain synthetic. Wger
operator-attested identity is not live verification, and the second-account gate
must remain closed. See [provider connection contracts](provider_connection_contracts.md).

13b's public service/transport contracts are in
`tests/application/test_wger_export_authority.py`. The real PostgreSQL export
state machine, retained upgrade, constraints, equal-payload pointer replacement,
UUID identity, overlapping sources/installations, lifecycle/rotation and injected
provider/ledger failures are in `tests/integration/test_wger_exports_integration.py`.
`tests/wger_export_support.py` is synthetic transport, not a provider emulator or
live verification. Tests executing two offline state machines do not open the
production second-account gate. Older readiness/payload-only fixtures explicitly
use `tests/payload_export_harness.py` to replace the coordinator; they are not
ownership or remote-lifecycle evidence. See [export contracts](wger_export_contracts.md).

14's source evidence/assessment contracts are in
`tests/integration/test_wger_evidence_integration.py`: retained historical quarantine,
installation/table keys, scoped empty/subwindows, moved logs, immutable provenance,
raw/omitted/failed windows, malformed pagination, UUID drift, idempotency, atomic
assessment/TM writes, calibration, lifecycle/default changes and failure isolation.
This uses the authoritative runner and real PostgreSQL; bound Wger clients use
synthetic read-only transport and temporary synthetic credentials. The existing
normalization/AMRAP/progression unit fixtures explicitly replace evidence ports;
they are not source-ownership or live-provider proof. See [14's contract](wger_evidence_contracts.md).

15's projections and consumer gates are covered by
`tests/domain/test_scoped_strength_facts.py`,
`tests/application/test_scoped_strength_consumers.py`, and the extended
recent-workout, context, profile-health and lifecycle suites. Real PostgreSQL
coverage in `tests/integration/test_scoped_strength_facts_integration.py` proves
null-TM exclusion, retained assessment freshness/recomputation, source/lifecycle
isolation, unknown versus zero load, coverage states and compatible volume
comparisons. The full 14/source/schema lane remains required. The completion
continuation adds `tests/domain/test_strength_difficulty.py`,
`tests/application/test_strength_completion.py` and
`tests/integration/test_strength_completion_integration.py`. These cover explicit
reporting authority and CLI review/record, original numerical thresholds, retained
upgrades, exact prescription/correction checks, report/grant constraints, concurrent
retries, source leases, lifecycle/default changes, rollback/lost commit responses,
freshness and reassessment. Provider transport and fault injection are synthetic;
PostgreSQL and the authoritative runner are real. See [15's contract](scoped_strength_facts.md)
and [completion semantics](strength_completion_contracts.md).

### Explicit profile jobs

Run `python -m pytest -q --run-postgres tests/integration/test_profile_commands_integration.py`
with the disposable database below. This covers the upgrade from revision 38,
invariants, real callback and child-process locks, profile and sender revocation,
scheduled slots, browser and CLI routing, partial delivery recovery, Wger import
identity and plan receipts. Identity, transport, clock and fault injection are
synthetic. Run the full integration lane for source leases, job recovery,
evidence, completion and schema regression coverage. The existing presentation
suites use an isolated command persistence port and cannot establish database
authority by themselves. See [command contracts](profile_command_contracts.md).

### Versioned coaching context

Run `python -m pytest -q tests/application/test_plan_generation_context.py tests/test_plan_generation_input_characterization.py tests/test_strength_test_service.py`
for snapshot semantics, both factory adapters and managed evaluation. The full
PostgreSQL lane includes retained local midnight, overlapping owners and a
measured zero in `test_profile_commands_integration.py`, assessment revisions
in `test_scoped_strength_facts_integration.py` and structured running isolation
in `test_postgres_integration.py`. See [snapshot v1](plan_generation_context.md).

The 17b factory regressions in `tests/domain/test_factory_prescriptions.py`
exercise generated rows. `tests/integration/test_coordinator_prescriptions.py`
uses the guarded database below for two overlapping command owners, real scoped
observations, persistence and previews. It substitutes owned TM receipts at
the read port and uses a synthetic Wger transport for journaled replacement
and retry. The other owner cannot export. This does not establish a second
executable account or a path for bootstrapping maxima.

### Compatibility retirement

Run the full lanes below. `tests/integration/test_compatibility_retirement.py`
upgrades revision 38 with overlapping health, mixed summaries, cycles and a
null plan, repeats the runner and coach reads after changing the default.
The plan persistence suite checks mixed repair rollback twice. See the
[consumer-to-test inventory](compatibility_retirement.md) for authorization,
commands, synthetic providers and the remaining restricted lanes.

### Disposable PostgreSQL integration

The fixture invokes the guarded development reset and authoritative runner. Start
a dedicated disposable database; never point this lane at the normal Compose
database, a developer database, or production.

```bash
docker run --rm --name pete-e-test-postgres \
  -e POSTGRES_DB=pete_e_test_local \
  -e POSTGRES_USER=pete_test \
  -e POSTGRES_PASSWORD=pete_test \
  -p 127.0.0.1:55432:5432 \
  -d postgres:15

export PETEEEBOT_TEST_DATABASE_URL=postgresql://pete_test:pete_test@127.0.0.1:55432/pete_e_test_local
python -m pytest -q -m integration --run-postgres
docker stop pete-e-test-postgres
```

The lane refuses to start unless all of these are true:

- `--run-postgres` was passed;
- `PETEEEBOT_TEST_DATABASE_URL` was set explicitly;
- the database name starts with `pete_e_test`;
- the database user contains `test`;
- the host is loopback-only.

After the guard passes, the fixture resets `public` and upgrades empty-to-head.
The schema-management integration file runs first in CI and covers
previous-release upgrade with retained data, linear baseline adoption, retired
reset-snapshot adoption, failed migration rollback/rerun, no-op-at-head,
readiness, repository smokes, and the guarded reset. Unit tests separately cover
manifest order and checksum drift. DAL tests use a real psycopg connection inside
a forced rollback transaction and verify that test rows are absent afterward.

### Installed artifact

```bash
python -m pytest -q -m artifact
```

This lane uses the pinned uv build tool to build both wheel and sdist from the
repository, including with local environments and generated metadata present.
It inspects both complete member lists and rejects tests, environments, scripts,
docs, logs, caches, deployment helpers, or unrelated namespaces. It requires the
allowlisted JSON, CSV, templates, static assets, and migrations.

It then creates a clean virtualenv outside the checkout, installs the runtime
graph from `uv.lock`, and installs the wheel with dependency resolution disabled.
From a non-repository working directory it smokes `pete --help`, `pete status
--help`, a side-effect-free command, actual phrase and cron loading, schema
migrations, API lifespan startup, and OpenAPI generation. It also asserts that
the installed package did not resolve from the source checkout.

W03 uses `tests/domain/test_equipment.py` and the guarded
`tests/integration/test_equipment_integration.py`. Run alongside the coordinator,
Wger evidence and export suites. The synthetic server checks decimal configuration
bodies and exact-ID readback. See [equipment policy](profile_equipment.md).

## Wider validation

Run all non-database lanes together with:

```bash
python -m pytest -q -m "unit or contract"
python -m pytest -q -m artifact
```

Run the unfiltered suite only when the PostgreSQL opt-in is intentional; without
it, the integration test is skipped by design:

```bash
python -m pytest -q
```

## Maintainability feedback ratchets

The repository measures combined line and branch coverage for the real-framework
unit/contract lanes. The 66% floor is the measured non-regression baseline from
the first maintainability tranche; do not lower it to accommodate a change.

```bash
coverage erase
coverage run -m pytest -q -m "unit or contract"
coverage report
coverage report --fail-under=100 \
  pete_e/domain/body_age_history.py \
  pete_e/domain/body_age_trend.py
coverage report --fail-under=100 pete_e/domain/metric_trends.py
coverage report --fail-under=100 pete_e/domain/weekly_narrative.py
coverage report --fail-under=100 pete_e/domain/weekly_plan_presentation.py
coverage report --fail-under=100 pete_e/application/daily_summary.py
coverage report --fail-under=100 pete_e/application/message_preview.py
coverage report --fail-under=100 pete_e/application/morning_report.py
coverage report --fail-under=100 \
  pete_e/application/coach_voice_types.py \
  pete_e/application/weekly_plan_context.py \
  pete_e/application/weekly_plan_message.py
coverage report --fail-under=100 \
  pete_e/infrastructure/apple_parser.py \
  pete_e/infrastructure/apple_parser_normalization.py \
  pete_e/infrastructure/apple_parser_stages.py \
  pete_e/infrastructure/apple_parser_types.py
coverage report --fail-under=100 \
  pete_e/infrastructure/apple_ingest_coordinator.py
coverage report --fail-under=100 \
  pete_e/infrastructure/plan_persistence.py
```

Static typing covers explicit completed-tranche scopes and should expand one
boundary at a time rather than suppressing the existing repository backlog. The
current strict scope includes the typed body-age history reader and pure trend
analyzer, the Steps/Sleep metric-trend boundary, the weekly narrative module,
the typed weekly-plan presentation
boundary, the application-owned daily-summary construction boundary, the typed
generic-message preview selection boundary, the typed morning-report build/send
decision and result, the
framework-free coach-voice request values, the weekly-plan message decision
boundary, the three
pure Apple parser boundary modules, and the pure Apple
ingest outcome/checkpoint coordinator. It also covers the domain-owned plan
repository port and typed full-plan normalization/cursor-writer boundary:

```bash
mypy
```

Ruff's intended lint scope is repository-wide Python. Formatting remains a
staged ratchet because a full pass would currently mix hundreds of mechanical
changes with behavioral work:

```bash
ruff check pete_e tests scripts
ruff format --check \
  pete_e/domain/repositories.py \
  pete_e/domain/body_age_history.py \
  pete_e/domain/body_age_trend.py \
  pete_e/domain/metric_trends.py \
  pete_e/domain/weekly_narrative.py \
  pete_e/domain/weekly_plan_presentation.py \
  pete_e/application/coach_voice_types.py \
  pete_e/application/daily_summary.py \
  pete_e/application/message_preview.py \
  pete_e/application/morning_report.py \
  pete_e/application/weekly_plan_context.py \
  pete_e/application/weekly_plan_message.py \
  pete_e/infrastructure/apple_parser.py \
  pete_e/infrastructure/apple_parser_normalization.py \
  pete_e/infrastructure/apple_parser_stages.py \
  pete_e/infrastructure/apple_parser_types.py \
  pete_e/infrastructure/apple_health_ingestor.py \
  pete_e/infrastructure/apple_ingest_coordinator.py \
  pete_e/infrastructure/plan_persistence.py \
  tests/domain/test_body_age_trend_analysis.py \
  tests/domain/test_body_age_trend_characterization.py \
  tests/domain/test_metric_trends.py \
  tests/domain/test_metric_trend_characterization.py \
  tests/application/test_metric_trend_consumers.py \
  tests/application/test_body_age_trend_consumers.py \
  tests/application/test_daily_summary.py \
  tests/application/test_daily_summary_characterization.py \
  tests/application/test_daily_summary_dependencies.py \
  tests/application/test_daily_summary_orchestrator_contract.py \
  tests/application/test_daily_sync_workflow_characterization.py \
  tests/application/test_message_preview.py \
  tests/application/test_message_preview_composition.py \
  tests/application/test_message_preview_dependencies.py \
  tests/application/test_morning_report.py \
  tests/application/test_morning_report_composition.py \
  tests/application/test_morning_report_dependencies.py \
  tests/application/test_coach_voice_types.py \
  tests/application/test_weekly_plan_application.py \
  tests/application/test_weekly_plan_message_dependencies.py \
  tests/application/test_weekly_plan_orchestrator_contract.py \
  tests/cli/test_daily_summary_cli.py \
  tests/domain/test_weekly_narrative_analysis.py \
  tests/domain/test_weekly_narrative_characterization.py \
  tests/domain/test_weekly_plan_presentation.py \
  tests/test_apple_ingest_adapter_contract.py \
  tests/test_apple_ingest_coordinator.py \
  tests/test_apple_parser_characterization.py \
  tests/test_apple_parser_stages.py \
  tests/infrastructure/test_plan_persistence.py \
  tests/infrastructure/test_plan_save_mapper_contract.py \
  tests/integration/test_plan_persistence_integration.py \
  tests/test_plan_persistence_characterization.py \
  tests/test_weekly_plan_message.py \
  tests/test_weekly_plan_message_characterization.py \
  tests/test_morning_report_fastapi_contract.py \
  tests/test_message_preview_fastapi_contract.py
```

See [Incremental maintainability tranches](maintainability_tranches.md) for the
selected boundary, before/after measurements, and future tranche order.

## J02 connection evidence

Run `python -m pytest -q tests/infrastructure/test_jefit_connection.py` for
synthetic transport, identity, scope and secret refusal cases. Use the guarded
PostgreSQL lane above with `tests/integration/test_jefit_connection_integration.py`
for lifecycle races, retained command authorization, overlapping sources and
W05 upgrade evidence. These tests require no provider settings or live requests.

## J03 storage evidence

Run `python -m pytest -q tests/infrastructure/test_jefit_evidence_contract.py`
for synthetic trees and omission handling. Use the guarded PostgreSQL lane
above with `tests/integration/test_jefit_evidence.py` for authority, isolation,
immutable revisions, rollback, readiness drift and populated J02 upgrade.
The Wger transport and J02 proof are synthetic. No live verification.

## J04 offline imports

Run `python -m pytest -q tests/infrastructure/test_jefit_reader.py tests/test_daily_sync_service.py`
for synthetic bounds, pages, access, throttling and daily regression coverage.
Under the disposable guard above run
`python -m pytest -q --run-postgres tests/integration/test_jefit_import.py`
for retained replay, concurrency, disconnect, revoked assignment, corrections,
moves, missing sessions, hidden logs, cache uncertainty and source isolation.
Use only mock transport, synthetic envelopes and the test database.

## J05 scoped history

Run `python -m pytest -q tests/application/{test_profile_workouts,test_profile_scoped_health,test_recent_workouts_authority,test_plan_generation_context}.py tests/infrastructure/test_jefit*.py tests/domain/test_scoped_strength_facts.py tests/test_schema_migrations.py --tb=short`
in Bash. Only authored proofs exercise eligible sessions. Include
`tests/integration/test_jefit_evidence.py` in the guarded disposable lane
to check that a stored audit pointer and subsequent empty attempt leave the
authorized report unavailable and another profile inaccessible.

## J06 source switch

Run `python -m pytest -q tests/application/test_workout_switch_boundary.py tests/application/test_profile_workouts.py tests/test_daily_sync_service.py --tb=short`.
Use the guarded PostgreSQL lane above for
`python -m pytest -q --run-postgres -m integration tests/integration/test_workout_switch.py tests/integration/test_profile_commands_integration.py tests/integration/test_jefit_evidence.py --tb=short`.
The backup exercise clones only databases created by that test's factory.
The scheduler is enumerated in process with synthetic dates and providers.
No cron, external delivery, live identity or production switch is tested.

The populated case seeds revision 44 using the earlier selection policy
only during setup. It closes the pool before cloning, copies private
synthetic envelopes separately and compares full rows and ledger entries.
Only the restore advances to 45. It runs the real command and lease checks,
appends a correction and rollback, and exercises fresh local jobs with
stub providers. Separate cases hold independent source leases, commands,
queued and running jobs, operation locks, pending deliveries and an uncertain
export. The clones share a disposable server. This gives no evidence about
off-host backup media or production recovery timing.

## J06V verification follow-up

Run `python -m pytest -q tests/infrastructure/test_jefit_verification.py`
for authored data-only samples, calendar boundaries, transport with a
mock TLS connection, exact set conversion, policy refusal and context.
Use the guarded disposable database above for
`python -m pytest -q --run-postgres tests/integration/test_jefit*.py tests/integration/test_workout_switch.py`.
The correction case stages only the synthetic fence. It checks three
immutable trees, full set-ID replacement, preservation, separate review
and a later empty result. Replay must leave all six receipts unchanged.
Keep the full J06 backup and rollback checks. Never substitute private
captures or live networking.

## J06T trial preparation

Run `python -m pytest -q tests/infrastructure/test_jefit_trial.py` for
calendar, strict envelope and delay cases. With the guarded disposable
PostgreSQL setup above, run
`python -m pytest -q --run-postgres -m integration tests/integration/test_jefit_trial_integration.py tests/integration/test_compatibility_retirement.py`.
Exercise the populated 45 upgrade, authority and revocation, concurrency,
replay, failed responses, pending reservations, blocked deadlines and
independent comparisons. Include the complete J06 and J06V lanes. No live
credential, network transport or real control sample is permitted.

## J06L operator runner

Run `python -m pytest -q tests/infrastructure/test_jefit_operator.py tests/infrastructure/test_jefit_verification.py`
and, under the disposable guard, `python -m pytest -q -m integration --run-postgres tests/integration/test_jefit_operator_integration.py`.
Synthetic inputs and a patched HTTPSConnection exercise the console down
to the wire boundary. Never invoke a real trial in test lanes.

## J06A readiness

Use the guarded PostgreSQL procedure above with
`tests/integration/test_jefit_readiness.py`. Synthetic grants, decisions,
fake PAT proofs and intercepted requests belong only in the disposable
fixture. Exercise the 46 to 47 upgrade, staged identity, shadow and fenced
captures, replay, quotas, uncertain sends, review expiry limits, correction,
absence, revocation, rotation and rollback. Retain the populated J06 restore
and the original trial isolation checks. Never run the operator trial as a test.

## J06B production boundary

Run `python -m pytest -q tests/infrastructure/test_jefit_console.py` for
synthetic proof files, MFA, staged versus authorized actions and transport
denial. Under the disposable database guard run
`python -m pytest -q -m integration --run-postgres tests/integration/test_jefit*.py tests/integration/test_workout_switch.py`.
Cover the populated upgrade, inert prior grants, exact dates, concurrent
total limits, intercepted exchange, shadow exclusion, checked owner review,
closed-day projection, revocation and unresolved attempts. The installed
artifact must include both console modules and revision 48. Never invoke
the live console, privileged helper or trial as a test.

## J06C deadline and recovery

Run `python -m pytest -q tests/infrastructure/test_jefit_deadline.py`.
The Linux alarm cases terminate isolated child processes using mocked
connections only. Under the guarded disposable PostgreSQL procedure run
`python -m pytest -q -m integration --run-postgres tests/integration/test_jefit*.py tests/integration/test_workout_switch.py --tb=short`.
Cover proof withdrawal during handshake, failure after independent 429
settlement, restart, rotation, successful throttle persistence, retained
receipts, trial isolation and rollback. Never invoke a real operator command.

## J06D daily observations

Use `python -m pytest -q tests/infrastructure/test_daily_activity.py tests/infrastructure/test_jefit_console.py`
and guarded `python -m pytest -q -m integration --run-postgres tests/integration/test_jefit_daily.py`.
Keep HTTPS intercepted. Check empty enrollment on upgrade, same-day replay,
caps, grant separation, positive observations, corrections, disappearance,
stop and rollback. The wheel includes the daily module and revision 49.
No test requires installing a timer or making an external request.
