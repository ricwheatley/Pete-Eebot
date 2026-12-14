> Historical design record. For current strength sources and operations, see [JEFIT operations](jefit_read_operator.md).

# Scoped strength facts and training-max policy (15)

[W04](exercise_performance_contracts.md#outcome-eligibility) adds separate
timed facts and keeps mixed time windows out of repetition-only decisions.
Physical sides multiply planned volume once. Actual logs always count once.
Legacy assessment fingerprints omit newly added null fields so an upgrade alone
cannot cause reassessment.

[Step 16](profile_command_contracts.md) supplies the retained profile and
source selection for operational reads. A command UUID never certifies a
workout. Retrying a completed import preserves the original observation time
and revision. Freshness, revision validity, availability, reported completion
and the owned-TM gate below remain independent of job status.

These are the implemented contracts for 15, including
[explicit reported completion and scoped personal difficulty](strength_completion_contracts.md).
See [the handoff](refactor_handoffs/15.md) for final verification and limits.

This contract supersedes the remaining global strength decision paths described
in [14's evidence contract](wger_evidence_contracts.md) and the earlier
[authority inventory](profile_authority_contracts.md). It does not enable another
Wger account, attribute legacy observations, or implement coordinator wiring.

## Authority and availability

`ScopedStrengthRepository` resolves an explicit positive profile through the
immutable Wger registry. Its source lease checks connection identity, activity,
disconnection and the immutable legacy execution slot before reading observations.
The evidence repository also serializes reads against source reconciliation.
Connection, profile, installation, account and observation-window metadata travel
with the derived facts. A failed scoped operation never calls a global reader.

Only current source-owned observations feed these calculations. Raw revisions,
omissions, day pointers, moved-ID invalidation, exact import retries, installation/
table reservations and UUID checks remain 14's authority. Legacy `wger_logs` and
their materialized views remain retained and separate. Current catalog muscle
assignments provide a shared projection, not historical prescription linkage.

| Fact | Eligibility and interpretation |
| --- | --- |
| Repetition workouts | Source/window coverage and catalog UUID checks precede grouping by source-local day and exercise. Sets/reps retain the existing repetition interpretation. They are not proven prescribed sets, sides or completed sessions. |
| External-load workload | Every represented accepted load must be known and the entire window available. A null load makes workload unknown; a known zero load can produce zero external kg, never zero bodyweight work. Top known weight is still useful when another set has unknown load. |
| Omitted activity | Accepted rows plus omissions are partial; all timed/distance omissions are unsupported; missing repetitions or failed/missing coverage are unavailable. Omissions remain attached. |
| Empty window | No represented repetitions; workload is null, never measured zero activity or non-adherence. |
| Freshness | Operational workload, health-shaped strength, comparisons and owned calibration require each relevant successful observation to be no older than seven elapsed days at read/write time. Older otherwise valid coverage is stale. Failed/incomplete/invalidated coverage remains unavailable. Historical dates can be explicitly refetched; an old training date alone is not stale evidence. |
| Daily health shape | Evaluate each observed day separately. A long health report does not make valid recent days disappear merely because earlier days were never fetched. Missing days are not filled with zero. Source and profile timezone names must match for a day-level health join; differing conventions withhold strength. |

No automatic resync, provider call or materialized-view refresh occurs during
these reads. The seven-day rule is an explicit conservative local eligibility
policy, not a provider guarantee or a change to repetition normalization.

## Planned versus actual volume and adherence

Validation selects the persisted plan first. A source-owned comparison then
rechecks its exact owner and uses the same inclusive seven-day window for live
plan rows and current actuals. The window must align to the plan's week and use
the profile/source day convention. Another plan, another profile or a null plan
cannot supply the denominator. The legacy plan lane has unavailable adherence.

Both sides use external kg x reps (x sets for prescriptions), with primary muscle
factor 1 and secondary factor 0.5. Each exercise/muscle mapping appears once,
with primary taking precedence if both mappings exist. This avoids the old
views' primary/secondary join multiplication and their invented 1 kg null load.
It is a current shared-catalog projection, not a measured physiological workload.

Missing muscle mapping, unknown target/load, incomplete/stale evidence, or a
planned muscle with no represented actual observations prevents an available
comparison. None becomes zero non-adherence. Positive-target/observed-zero
external-load comparison is permitted and explicitly remains an external-load
proxy. Existing recovery and volume-ratio adjustment formulas are unchanged.

The snapshot names `comparison_kind=external_load_volume_proxy` and
`prescription_completion=unavailable`. Source coverage/provenance also enters
the readiness source summary and decision hash. Coincident dates and exercise
IDs do not establish that a specific prescription was completed. The optional
profile adherence method requires the exact profile's plan; there is no global
retry when selection fails.

## Training maxima and retained assessments

**No persisted profile is eligible for null-owned TMs**, including the active
default and a new non-default profile with no owned values. Defaults, bindings,
plan metadata and export mappings cannot prove whose historical maxima these
are. Null-owned history remains readable only in the explicit settings-only/null
legacy lane. Storage is retained; no adoption or migration-time recomputation.

Owned readers select the latest source-verified owned TM per lift and verify its
immutable assessment result, date, exact input revisions and full coverage
snapshot. A newer stale verified result does not fall back to an older result,
another profile, an unverified owned value or a null-owned maximum. Disconnected,
inactive and execution-disabled sources provide no operational TMs. Reporting
ports missing an owned reader also return unavailable rather than calling legacy.

Historical assessments do **not** expire just because their fetch is old. They
describe a historical test. Their eligibility is revision-based: any replacement
of the selected coverage/input snapshot, including an identical newly fetched
response, requires managed reassessment. An exact retry of the same import UUID
does not invalidate it. Corrections, omissions, failed window attempts, moved
IDs, missing current rows or catalog UUID drift make the old value ineligible.
All original assessment snapshots and pre-14 quarantine records survive.

Recomputation uses 14's existing managed workflow: the same authoritative
assessment plan/stage, an active episode, an active or completed assessment
stage, active profile and executable connected source. A completed episode is
not reopened by a new binding or fetch. Recompute eligible episodes after an
explicit source fetch; otherwise retain history. Empty results write no zero
TMs. No arbitrary-ID trust, source-label exemption, bootstrap maximum or
historical-plan rewrite is introduced.

Default-resolved generation now uses the resolved persisted profile's TM reader
as well as managed generation. A failing persisted-profile lookup now aborts
before settings-only TM selection; a genuinely absent profile remains the explicit
legacy lane. Missing maxima preserve the existing prescription
validation failure: a new profile cannot borrow another athlete's maxima to
obtain a loaded percentage plan. Providing an initial owned assessment when the
existing workflow cannot create one needs a separately reviewed onboarding
contract; account activation remains closed. The legacy percentage-target repair
helper is unavailable for owned plans before any legacy assessment/TM read or
write. The orchestrator performs that same gate before sync, which otherwise
could invalidate TMs during a repair that cannot proceed. Both loaded generators
require all four owned maxima; the assessment generator cannot bootstrap a profile
without them. Transactional owned repair and a new onboarding algorithm are not
supplied by this compatibility helper. The [completion contract](strength_completion_contracts.md)
records this reviewed limit.

## Difficulty and stable episode prescriptions

Personal state now uses [explicit operator-reported completion](strength_completion_contracts.md)
and separate source-owned performance observations. New local `strength-completion`
review/record commands pin exact owned workout prescriptions, actor, explicit
performed date, correction predecessor and retry identity. No completion is inferred
from provider dates, names, sessions, targets, export mappings or new bindings.
Unknown reports and changed prescriptions withhold eligibility; all reports survive.

The existing 26-week window and 365-day/24-occurrence/75%/three-nondeclining first
unlock and 56-day/eight-at-cap/75% subsequent thresholds remain. Occurrences are
prescribed exercise rows, not workout days. Global unlock history is retained
unchanged and excluded. Earned grants and their source/report/input snapshots are
scoped to one profile and connection. Changed inputs require explicit scoped
reassessment; exact import-ID retries do not. Reassessment retains prior chains
and atomically changes only the profile's current pointer.

New selection requires a revision-valid grant chain and fresh, available current
operational evidence. Otherwise it uses cap 2 with an explicit unavailable reason;
this now protects a functional scoped state implementation, rather than substituting
for one. No provider call occurs during reads, reports or reassessment. Only the
immutable legacy Wger slot can evaluate difficulty. A local report for another
profile does not enable that profile's Wger connection.

Factory and new episode selections pass the exact profile. Shared catalog
eligibility remains shared. Existing assignments keep their recorded prescriptions,
without rerandomizing, rechecking eligibility or importing their cap into new state.
The grant ledger, reports and source snapshots are authority; generated metadata
only describes the selected policy. New blocks use [17b coordination](unified_global_planner.md) without changing these grants.

## Consumer inventory and limits

| Consumer | Current result in 15 |
| --- | --- |
| `/recent_workouts`, nested coach state | Existing principal/profile authorization precedes scoped strength loading. Restores represented repetitions with explicit window, source, omission, status and load-status metadata. Scoped failure is unavailable. |
| `ProfileHealthReader`, scheduled messaging | Optional strength uses only the exact profile/source history with matching day convention. No global strength overview or fallback, including absent-profile daily messages. The old `include_global_strength` keyword is retained for compatibility but controls scoped strength only. |
| Public health metrics/overview/history | Existing callers continue disabling optional strength. Big Four global overview rows are not restored. This is deliberate withholding, not missing zero values. |
| Validation/readiness | Live source-owned comparison; no `actual_muscle_volume` or `plan_muscle_volume` dependency. Unknown comparisons cannot trigger volume adherence decisions. Scoped health rules remain unchanged. |
| Progression/calibration | Existing leased owned evidence and owner/previous-target rechecks, plus seven-day freshness before formula execution and writes. Explicit null-plan legacy calibration remains separate. |
| Generation context, goal state and TM dates | Current owned TMs for every persisted profile; no null fallback, including a missing scoped port. Retained context enums still decode historical diagnostics. |
| Optional `ContextAssembler` | Accepts a separately supplied `ProfileStrengthReader`; absent/failed input never calls global strength/TM/adherence DAL ports. Unknown strength workload is null with insufficient-data flags. Cutoff is the day before generation. Production instead projects the assembled snapshot and its leased strength window directly. |
| Difficulty consumers | New factory/episode selections use exact-profile reported-completion state, or cap 2 with explicit unavailability. Existing prescriptions remain stable. |
| Legacy DAL and warehouse | [18](compatibility_retirement.md) removed mixed readers and date-based unlock inference. Shared refreshes remain operator analytics. Explicit local null-plan lift history, assessment and calibration stay unverified and separate. |

Revision `20260909_scoped_strength_completion` adds retained reports, correction
pointers and scoped difficulty grants using the authoritative runner. All prior
SQL checksums and historical records remain intact. Upgrade/retention, constraints, source overlap,
failure/retry and lifecycle proof use the disposable PostgreSQL lane; synthetic
provider transport is not live verification. Only the immutable legacy Wger slot
executes. API v2, checked-in 2.5.0 schema, pinned upstream 2.5, operator-attested
identity, unknown-only performance rules and provider-output algorithms remain.

## J05 reporting boundary

The [scoped reader](jefit_evidence_contracts.md#j05-scoped-history) checks
the returned owner, calendar, window and retained Wger connection for recent
workouts and generation. Daily projections carry the owner and zone for
validation before joining health. Keep the existing Wger status, freshness,
load eligibility and repetition interpretation. The separate JEFIT window
cannot fill a missing day, prove adherence or alter any strength decision.

## J06 history lease

For a [fenced profile](jefit_evidence_contracts.md#j06-source-selection)
the only Wger reporting window is the eligible pre-boundary prefix. The
lease still requires an active owner, connected immutable legacy slot,
matching calendar and retained target. No training maxima, calibration,
reconciliation or difficulty selection is unlocked by historical access.
Keep the original rows, coverage revisions and explicit reports intact.
