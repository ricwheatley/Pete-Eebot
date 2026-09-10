# Initial authority and rollout contracts

15 now supplies [explicit reported completion and scoped difficulty](strength_completion_contracts.md).
Operator reports establish exact owned prescription completion; Wger observations
remain separate performance evidence. No provider/export mapping supplies completion
authority, no historical row is attributed, and all existing rollout gates remain.

Current strength policy is [15's scoped-fact contract](scoped_strength_facts.md).
The original 12 audit below remains the historical authority baseline. Normal
profile workout responses now restore only eligible source-owned repetitions,
with separate repetition/load availability and source-window metadata. No
requester/command gate is relaxed. All persisted profiles exclude null-owned TMs;
scoped failures never fall back to global strength, including trusted messaging.

Recorded by deliverable 12 (2026-09-06). The [working plan](refactor_delivery_plan.md)
owns sequencing; this document records the initial contracts and consumer audit.
These are transitional restrictions, not a claim of complete coaching isolation.

## Authority and exposed boundaries

The authenticated requester, coached profile, owning aggregate, provider
connection, and delivery recipient are different identities. Resolve browser
profile selection through `ProfileService` with an explicit principal; an
operator is assignment-scoped. Owners and machines with `profiles:read:any`
have global profile-read authority. Slugs, known IDs, dates, names, job requester
IDs, and diagnostic metadata do not confer target or evidence authority.
Missing and unassigned profiles return the same `404 profile_not_found`.
Omitted selection uses the assigned active default or first assigned active
profile. An unassigned browser user cannot use the settings-only fallback.

`MetricsService.recent_workouts` requires a principal even for direct calls.
It resolves once and passes the result to `ProfileRunningReader`; no global
running query remains in that reporting method. The prior unrestricted workout
report has been removed rather than retained as a diagnostic. Both HTTP mounts
(`/recent_workouts` and `/api/v1/recent_workouts`) accept optional `profile`.
`window`, `running`, `strength`, and availability booleans remain compatible.
`strength=[]`, `strength_available=false`, `strength_status="unavailable"`, and
`strength_reason="profile_scoped_evidence_not_available"` explicitly mean unknown
strength evidence, not no training. Running status distinguishes `available`,
`empty`, and `unavailable`; a failed scoped reader never retries globally.
The same strength withholding applies to the nested coach-state workout report.

Public metrics overview, daily summary, health history and normal coach-state
construction disable the narrow global strength join. Existing null/missing
metric representations apply. Trusted in-process machine composition can still
supply a profile-bound health reader for scheduled compatibility output; browser
callers cannot substitute a resolved profile or reader. Retire that global
strength compatibility in 15, along with its consumers.

### Transitional command policy

Commands that still operate on global resources or resolve defaults during
execution require an owner or `commands:execute:global`. Global read permission
alone is insufficient. The configured primary API key explicitly receives both
`profiles:read:any` and `commands:execute:global`, preserving its existing trusted
machine operations. Named local read principals do not automatically receive
command scope. Existing session role and CSRF checks still apply.

`/run_pete_plan_async` has no supported profile target until 16. Its entire
execution scope is therefore global and requires global command authority
before rate limiting, job creation or enqueueing. An assigned operator is denied
even if assigned the current default: resolving that default now would not pin
the subprocess target across retries or a later default change. Owner/key
operations retain the current CLI, job storage and default-selection behaviour.
This is an access restriction, not an interim profile-job implementation.

The same restriction applies to API sync and browser sync, Withings sync, Apple
ingestion, Wger replacement, generation, lifecycle start, Sunday review,
message preview/resend, and morning report preview/send. Scoped nutrition and
self-service MFA retain their existing operator/assignment or self authority.
Browser deployment and user administration already require owner authority.
Scheduled/CLI/Telegram workflows remain trusted local/system entry points;
they are not authorized multi-profile command interfaces. Deliverable 16 must
carry immutable target IDs through jobs/retries and delivery, specify revocation,
inactive-profile and disconnected-source handling, and never redirect work.

## Legacy lanes: compatibility is not historical ownership

| Data family | Current permitted null-owned access | Owner of remaining work |
| --- | --- | --- |
| Health and structured Apple running | Settings-only ID reads null rows; active persisted default combines owned and null rows; other profiles read owned rows only. DAL checks persisted default/active state. Deduplicate before aggregation. | 13a stable ingestion sources; 18 retirement |
| Nutrition | Same active-default/settings-only read lane; updates check persisted owner/default eligibility and known IDs do not bypass it. | 16 explicit automation targets; 18 retirement |
| Plans | Effective whole-plan legacy fallback only without an owned active plan or managed episode; explicit IDs require persisted owner or sole active eligible legacy plan. No merge or adoption of historical plans by metadata. | 18 retirement |
| Training maxima | Source-verified owned values first; 14 retains/quarantines unproven historical owned values. 15 excludes null-owned values from every persisted profile; only exact current source-assessment values are eligible. | 15 policy in scoped_strength_facts.md; no default-based ownership inference |
| Wger logs, strength actuals/adherence/difficulty | Legacy history has no proven profile ownership. 15 restores eligible source-owned repetitions and external-volume proxies; global personal unlocks are excluded; explicit reported completion feeds scoped grants. | 14 evidence foundation; 15 reported completion and personal unlock state |

Do not infer ownership from current default, dates, exercise names, devices,
provider labels, or Telegram recipients. A default change cannot reparent owned
history. Null history remains an explicit compatibility lane; removing it or
assigning it needs a recorded migration/product decision. Historical results/TMs
created from ambiguous logs also need provenance review in 14; profile-owned
outputs do not prove their source evidence was owned.

## Consumer and command audit

| Surface / actual implementation | Immediate policy in 12 | Residual owner |
| --- | --- | --- |
| `metrics.py` / `MetricsService.recent_workouts` and coach-state nested workouts | Application principal + scoped running; strength unavailable for every principal | 14/15 scoped strength restoration |
| `MetricsService` profile health APIs; `WebConsoleReadModel.trends` | Scoped health and running; public construction omits global strength | 15 scoped derived facts |
| `ProfileHealthReader` used by orchestrator, daily/weekly messages, readiness/validation | Trusted scheduled/local compatibility still permits narrow global strength; browser global preview/send commands are gated | 15 evidence/derived facts; 16 targets/recipients |
| `goal_state`, managed context and training-max readers | Preserve documented per-lift null TM policy; profile-owned maxima selected by profile | 14 ambiguous previously derived maxima; 15 null TM eligibility |
| `StrengthTestService`, `ProgressionService`, `domain/lift_log.py`, validation and calibration | Trusted workflow still uses `load_lift_log`, `actual_muscle_volume`, global difficulty/adherence; exposed global commands gated | 14 logs/assessment; 15 aggregation/unlocks |
| `MetricsService.overview/daily_summary`, legacy DAL mixed summary/body-age methods; `PlanService.decision_trace` | Trusted local compatibility methods only; public routes use authorized profile alternatives | 18 adapter/view retirement |
| `user_notes` (currently an empty, not-configured placeholder) | Explicit global read check in application method and authenticated route reserves a safe diagnostic contract | 16/18 decide whether to add profile-owned notes or retain global diagnostics |
| API logs/status/Prometheus; browser status/logs/alerts/scheduler/jobs/history | Global read authority before loading. Job requester metadata does not authorize all job output. Owner navigation reflects restriction. | 16 job visibility and connection-aware operation reports; 18 retained diagnostics inventory |
| `/sse`, `/healthz`, `/readyz` | Clock-only stream, liveness and coarse readiness remain unchanged; no athlete data | No personal-data target |
| `plan.py`, `status_sync.py`, browser operations | Global command gate before execution; API key remains explicit trusted global actor | 16 durable targets, execution-time authority, recipient/time-zone/lock policies |
| Provider ingestion/export/reconciliation | 13a durably binds source/profile/client selection; additional Wger execution remains gated | 13b export state implemented; 14 reconcile isolation; 15 derived decisions |
| `ContextAssembler` and coordinator | Coordinator already executes; optional evidence assembler is unwired. No algorithm or prescription change in 12. | 17a context; 17b wiring and actual prescription propagation |

## Connection identity and staged rollout

13a implements durable source/connection identity separate from rotating
credentials; see [provider connection contracts](provider_connection_contracts.md)
for the supported explicit transition and operational policy. Existing configured sources need an explicit operator-supported
binding; default resolution on each ingestion is not a durable binding. Dropbox
is the HealthAutoExport source (account plus folder/checkpoint identity), not an
Apple OAuth integration. Withings token rotation must preserve connection identity.
Wger remote object IDs and export/reconciliation state must carry server/account
identity. [W01's evidence baseline](wger_payload_outcome_contracts.md) identifies
API v2 / the 2.5.0 snapshot and upstream 2.5 source, integer resource IDs scoped
to installation/table, and exercise UUID identity across installations. The
deployed release remains unverified. Routine listing can include public objects;
the current first name/date match is not owner authority. Finalize connection
keys and reconnect policy in 13a, authoritative remote mappings in 13b, and log
keys/reconciliation in 14. Secrets must not become identity or appear in audit.

W02's [UUID performance metadata](exercise_performance_contracts.md) is shared
catalog knowledge, not a connection registry or historical evidence attribution.
Unknown-only seeding and transient omission reasons preserve that distinction.
14/15 must retain and scope unavailable/unsupported evidence before aggregation;
an empty repetition import does not prove no activity. No authority gate changes.

13a settles cardinality as one lifetime connection per provider/profile and one
owner per provider account (Dropbox namespace and immutable folder pair included).
Disconnect retains identity, credentials, checkpoints and data; same-identity
reconnect never reparents them. Sharing, transfer, folder/server replacement,
identity/timezone rebinding and hard deletion are unsupported without a reviewed
migration. Historical attribution is not performed. Withings keeps OAuth userid;
Dropbox verifies account/namespace/folder IDs; Wger requires operator-attested
numeric account ID plus installation UUID/canonical URL. Source timezone is fixed
at bind time, independent of later profile defaults/timezone changes.

The existing configured source is explicitly bound into an immutable legacy slot;
only that Wger slot can execute. There is no dynamic fallback after disconnect,
failed credentials or a changed/deactivated default. Additional health sources
support explicit manual selection; source-specific scheduling/jobs remain in 16.
13b implements [authoritative export/replacement state](wger_export_contracts.md);
14/15 still own Wger evidence and derived facts. Null plans are now export-ineligible,
and historical export rows never authorize remote reuse/deletion. New exports
require a persisted owner and retain their immutable connection across retries.
These policies supersede 12's unresolved 13a choices; erasure/transfer/source-replacement and historical attribution still
require separately scoped review.

Do not enable a second Wger connection until 13a/13b/14 have safe selection,
remote IDs, export replacement, reconciliation (including empty windows), retries
and consumers, with disposable PostgreSQL and provider-contract proof. 15 must
scope remaining derived decisions before claiming coaching decision isolation.
Retain shared provider, token-refresh, warehouse and resource locks until the
resources they protect are actually separated; 16 owns concurrency refinement.
17a defines snapshot provenance/cutoffs/availability; 17b must make candidate,
persisted prescription, preview, trace and Wger output agree. 18 retires legacy
paths only after migration/retention/rollback evidence. No activation, deployment,
provider mutation or historical reassignment is authorized by this document.

## 14 evidence boundary

[Source-owned Wger evidence](wger_evidence_contracts.md) now isolates raw logs,
session references, omissions and observation windows. Managed assessment and
owned-plan calibration use the persisted plan owner's source and retain leases
through writes. Known plan IDs/dates/metadata never substitute for source evidence.
Pre-14 owned results/TMs are retained and quarantined; usable new owned TMs require
an exact source-assessment reference. Null-TM eligibility remains 15's decision.
No public strength response or global-command gate is relaxed. Legacy strength
views do not consume new owned observations; 15 retains remaining consumers and
additional accounts stay disabled until all applicable gates pass.
