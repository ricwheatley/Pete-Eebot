# Scoped strength facts and training-max policy (15)

Status: **15 remains in progress**. These are the implemented contracts, not a
claim that all acceptance gates passed. The personal unlock-state criterion
remains unmet; see [the handoff](refactor_handoffs/15.md).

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
as well as managed generation. Missing maxima preserve the existing prescription
validation failure: a new profile cannot borrow another athlete's maxima to
obtain a loaded percentage plan. Providing an initial owned assessment when the
existing workflow cannot create one needs a separately reviewed onboarding
contract; account activation remains closed. The legacy percentage-target repair
helper is unavailable for owned plans before any legacy assessment/TM read or
write. Generate valid owned prescriptions through the managed workflow instead;
transactional owned repair is not supplied by that compatibility helper.

## Difficulty and stable episode prescriptions

The old global unlock state is retained but is **ineligible for new selection**.
The existing algorithm's date/exercise matches do not prove prescribed-session
completion. Source scoping alone cannot turn those matches into that evidence.

The conservative policy for new selections is the initial cap of 2, carrying
the explicit profile ID and `prescription_completion_linkage_unavailable`.
Automatic new personal unlocks remain unavailable until an authoritative
completion contract exists. No global history is aggregated or copied into a
profile cap. Null/legacy new selections also cannot reuse the old personal cap.
Shared catalog difficulty/eligibility metadata and candidate selection remain
shared. Existing episode assignments are retained as that episode's prescriptions;
their recorded cap is not evidence granting new unlocks to any profile.

This temporarily withholds decision eligibility without manufacturing a new
per-profile unlock ledger from ambiguous history. It does not implement scoped
personal unlock state or complete that acceptance criterion. Resolve the
authoritative completion contract and scoped state in the **15 continuation**,
or explicitly obtain a product-scope decision before changing the criterion.
It is not implicitly deferred to 16, 17a/17b, or W03/W04/W05.

## Consumer inventory and limits

| Consumer | Current result in 15 |
| --- | --- |
| `/recent_workouts`, nested coach state | Existing principal/profile authorization precedes scoped strength loading. Restores represented repetitions with explicit window, source, omission, status and load-status metadata. Scoped failure is unavailable. |
| `ProfileHealthReader`, scheduled messaging | Optional strength uses only the exact profile/source history with matching day convention. No global strength overview or fallback, including absent-profile daily messages. The old `include_global_strength` keyword is retained for compatibility but controls scoped strength only. |
| Public health metrics/overview/history | Existing callers continue disabling optional strength. Big Four global overview rows are not restored. This is deliberate withholding, not missing zero values. |
| Validation/readiness | Live source-owned comparison; no `actual_muscle_volume` or `plan_muscle_volume` dependency. Unknown comparisons cannot trigger volume adherence decisions. Scoped health rules remain unchanged. |
| Progression/calibration | Existing leased owned evidence and owner/previous-target rechecks, plus seven-day freshness before formula execution and writes. Explicit null-plan legacy calibration remains separate. |
| Generation context, goal state and TM dates | Current owned TMs for every persisted profile; no null fallback, including a missing scoped port. Retained context enums still decode historical diagnostics. |
| Optional `ContextAssembler` | Accepts a separately supplied `ProfileStrengthReader`; absent/failed input never calls global strength/TM/adherence DAL ports. Unknown strength workload is null with insufficient-data flags. Cutoff is the day before generation. Production wiring and prescription propagation remain 17b. |
| Difficulty consumers | New factory/episode selections carry the explicit profile; initial-cap unavailable policy above. Existing prescriptions remain stable. |
| Legacy DAL lift/volume/overview helpers and warehouse refreshes | Retained trusted compatibility/diagnostic adapters; no scoped consumer falls back to them. Explicit null assessment/calibration remain legacy, unverified lanes. Removal remains 18. |

There is no new schema revision: reads use 14's authoritative schema and all
historical records remain intact. Upgrade/retention, constraints, source overlap,
failure/retry and lifecycle proof use the disposable PostgreSQL lane; synthetic
provider transport is not live verification. Only the immutable legacy Wger slot
executes. API v2, checked-in 2.5.0 schema, pinned upstream 2.5, operator-attested
identity, unknown-only performance rules and provider-output algorithms remain.
