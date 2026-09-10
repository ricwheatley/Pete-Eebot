Continue **16: Explicit-profile jobs, delivery and coordination** in
`docs/refactor_delivery_plan.md`. Stop after 16; do not start 17a/17b or W03/W04/W05.

Read applicable AGENTS.md, the full working plan, the handoff index and handoffs
`12.md`, `W02.md`, `13a.md`, `13b.md`, `14.md` and all of `15.md`, including its
2026-09-10 completion. Read `docs/profile_authority_contracts.md`,
`docs/provider_connection_contracts.md`, `docs/wger_export_contracts.md`,
`docs/wger_evidence_contracts.md`, `docs/scoped_strength_facts.md`,
`docs/strength_completion_contracts.md`, `docs/wger_payload_outcome_contracts.md`,
`docs/exercise_performance_contracts.md`, `docs/strength_programme_episodes.md`,
`docs/plan_generation_context.md`, `docs/testing.md` and `docs/schema_management.md`.
Inspect Git state and actual callers; preserve unrelated work and completed gates.

Implement 16's explicit target contract across CLI, browser/API, scheduled and
Telegram paths. Authorize before enqueueing; persist exact target and requester
identity so execution and retries never resolve a changed default. Define revoked
authority, inactive-profile and disconnected-source behavior without redirecting
work. Route delivery to explicit authorized recipients using profile-local dates.
Prove retry/deduplication across default and local-date changes. Protect actual
shared aggregates/connections across workers while allowing independent work;
retain and explain correctly shared provider/token/warehouse/schema locks.

Preserve 15's leased scoped facts, compatible volume proxies and explicit
availability. No persisted profile may use null-owned TMs, including a new
non-default without maxima or after profile-resolution failure. Changed assessment
inputs require managed reassessment; exact import-ID retries do not. Operational
facts/calibration need seven-day observation freshness; historical assessment
eligibility is revision-based. Unknown load and empty repetitions are not zero
activity. No scoped failure may fall back to global personal facts.

Preserve exact operator-reported completion, immutable reports/grants, correction
pointers, scoped unlock thresholds and explicit reassessment. Reports are not
provider-certified completion; dates, names, bindings, defaults, plan metadata
and export mappings cannot manufacture provenance. Retain global/quarantined
history and existing episode prescriptions. Missing owned maxima still block both
loaded generators; owned target repair remains unsupported and rejects before
sync. Do not add bootstrap or repair exemptions. Any future replacement must prove
owned inputs and recheck workout ownership/previous values before writing.

Preserve 14's raw/revision/current/day evidence, omissions, coverage, moved IDs,
exact retry identities, catalog UUID checks and leases; 13a credentials/identity;
and 13b intents, journals, pointers and exact-ID recovery. Only the immutable legacy
Wger slot executes, even after disconnects/default changes. Keep additional
accounts disabled. Identity remains operator-attested and deployed behavior
unverified. Preserve API v2, schema 2.5.0, upstream 2.5, unknown-only performance
rules and repetition/provider-output algorithms. Coordinator evidence wiring and
prescription propagation remain 17b. Do not mutate live provider accounts.

Run meaningful checks under `docs/testing.md`. Persistence changes require the
authoritative runner and disposable PostgreSQL proof of retention, constraints,
idempotency, overlapping profiles/sources, lifecycle/default changes and failure/
retry isolation. Current schema head is `20260909_scoped_strength_completion`;
preserve applied SQL/checksums. Distinguish synthetic contracts from live proof.
Review the final diff, update domain references and the working plan, create
`docs/refactor_handoffs/16.md` with dated results/limits/decisions, and update the
index and `next_prompt.md` for the next unmet deliverable. Commit only task-owned
changes locally; do not push or deploy. Report outcome, verification, limits and
commit hash, then end with the exact copyable next prompt matching the checked-in file.
