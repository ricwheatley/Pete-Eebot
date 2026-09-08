Implement **15: Scoped derived training facts and legacy TM policy** from
`docs/refactor_delivery_plan.md` in this repository. Stop after 15.

Read applicable AGENTS.md, the full working plan, the handoff index and handoffs
`12.md`, `W02.md`, `13a.md`, `13b.md` and `14.md` first. Read
`docs/wger_evidence_contracts.md`, `docs/provider_connection_contracts.md`,
`docs/wger_export_contracts.md`, `docs/profile_authority_contracts.md`,
`docs/wger_payload_outcome_contracts.md`, `docs/exercise_performance_contracts.md`,
`docs/strength_programme_episodes.md`, `docs/plan_generation_context.md`,
`docs/testing.md` and `docs/schema_management.md`. Inspect Git state and actual
callers; preserve unrelated work and 12's authority gates.

14 writes separate source-owned Wger raw/revision/current/day evidence and session
references. Legacy `wger_logs` remain unassigned; new owned imports do not feed
legacy derived views. Use immutable connection/profile/installation/account
authority before aggregation. Preserve scoped empty-window reconciliation, moved
IDs, exact retry identities, durable omissions/coverage, catalog UUID checks and
source leases. Empty repetitions are not zero activity; preserve unknown versus
zero load and unsupported, unavailable, partial and stale evidence.

Managed assessment/calibration now use leased plan-owner evidence. Results/TMs
retain exact source-assessment inputs; calibration writes recheck workout ownership
and previous values. All pre-14 owned results/TMs are retained/quarantined, and
unverified owned TMs are excluded. Do not infer provenance from new bindings,
defaults, dates, names, plan metadata or export mappings. Settle null-owned TM
eligibility explicitly, including a new non-default profile without owned maxima.
Define freshness/recomputation eligibility for retained scoped assessments when
their input observations change. Preserve historical records and provenance.

Scope workload, actual/planned volume comparisons, adherence, personal difficulty/
unlock state and their consumers. Audit `postgres_dal.py`, `actual_muscle_volume`,
`wger_evidence_repository.py`, `profile_health.py`, `validation_service.py`,
progression/calibration, readiness, context assembly, coach state, reporting and
messaging. Filter before aggregation and use compatible ownership/windows for
plans and actuals. No global fallback after scoped failure. Restore profile-facing
strength only where its authority and availability contracts are proven.

Only the immutable legacy Wger slot executes. Keep additional accounts disabled
until every applicable selection/catalog/export/reconciliation/consumer gate passes,
including after disconnects/default changes. Preserve 13a credentials/identity and
13b intents, journals, UUID checks, pointer correctness and exact-ID recovery.
Wger account/installation identity remains operator-attested; deployed behavior is
unverified. Preserve API v2, the 2.5.0 schema, pinned upstream 2.5, unknown-only
production performance rules and repetition/provider-output algorithms. Do not
start 16, 17a/17b or W03/W04/W05. Coordinator evidence wiring and prescription
propagation remain in 17b. Do not mutate live provider accounts.

Run meaningful checks under `docs/testing.md`. Persistence changes require the
authoritative runner and disposable PostgreSQL proof of retention, constraints,
idempotency, overlapping profiles/sources, lifecycle/default changes and failure/
retry isolation. Distinguish synthetic provider contracts from live verification.
Review the final diff, update domain references and the working plan, write
`docs/refactor_handoffs/15.md` with exact results, limits, policy decisions and
prerequisite conclusions, and update the index. Rewrite `next_prompt.md` for 16
if complete; otherwise leave a 15 continuation.

Commit only task-owned code, tests, documentation and handoff locally. Do not push
or deploy. Report outcome, verification, limits and commit hash, then end with the
exact copyable next prompt matching the checked-in file.
