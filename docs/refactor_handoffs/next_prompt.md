Continue **15: Scoped derived training facts and legacy TM policy** in
`docs/refactor_delivery_plan.md`. Stop after 15; do not start 16.

Read applicable AGENTS.md, the full working plan, the handoff index and handoffs
`12.md`, `W02.md`, `13a.md`, `13b.md`, `14.md` and `15.md` first. Read
`docs/scoped_strength_facts.md`, `docs/wger_evidence_contracts.md`,
`docs/provider_connection_contracts.md`, `docs/wger_export_contracts.md`,
`docs/profile_authority_contracts.md`, `docs/wger_payload_outcome_contracts.md`,
`docs/exercise_performance_contracts.md`, `docs/strength_programme_episodes.md`,
`docs/plan_generation_context.md`, `docs/testing.md` and
`docs/schema_management.md`. Inspect Git state and actual callers; preserve
unrelated work and completed authority gates.

15 already implements leased source-owned workload, compatible plan/actual volume
proxies, availability, profile consumers and revision-verified owned TMs. Preserve
these changes. No persisted profile may use null-owned TMs, including a new
non-default without owned maxima. Retain all historical/quarantined records.
Changed assessment inputs require managed reassessment; exact import-ID retries
do not. Operational facts/calibration require seven-day observation freshness;
historical assessment eligibility is revision-based. No scoped failure may fall
back to global facts. Empty repetitions and unknown load are not zero activity.

The unmet acceptance criterion is scoped personal difficulty/unlock state.
Global unlock history is retained but excluded; new selections temporarily use
cap 2 with completion unavailable. This is not completion of 15. Establish an
authoritative completion-evidence contract, then implement scoped state and its
consumers. Do not infer completion or provenance from dates, exercise/name
matches, new bindings, defaults, plan metadata or export mappings. If the evidence
cannot support the existing rule, surface the material product-scope choice
before replacing it or declaring the temporary unavailable policy sufficient.
Preserve existing episode prescriptions. Review owned onboarding and target-repair
limits: missing owned maxima block loaded percentage generation, and the legacy
repair helper rejects owned plans. Any replacement must prove owned inputs and
recheck workout ownership/previous values before writing.

Preserve 14's raw/revision/current/day evidence, omissions, coverage, moved IDs,
exact retry identities, catalog UUID checks and source leases. Only the immutable
legacy Wger slot executes, including after disconnects/default changes. Preserve
13a credentials/identity and 13b intents, journals, pointers and exact-ID recovery.
Keep additional accounts disabled. Identity remains operator-attested; deployed
behavior is unverified. Preserve API v2, schema 2.5.0, upstream 2.5, unknown-only
performance rules and repetition/provider-output algorithms. Do not start
17a/17b or W03/W04/W05; coordinator wiring and prescription propagation stay in
17b. Do not mutate live provider accounts.

Run meaningful checks under `docs/testing.md`. Persistence changes require the
authoritative runner and disposable PostgreSQL proof of retention, constraints,
idempotency, overlapping profiles/sources, lifecycle/default changes and failure/
retry isolation. Distinguish synthetic contracts from live verification. Review
the final diff, update domain references and the working plan, append dated
results/limits/policy decisions to `docs/refactor_handoffs/15.md`, and update the
index. Rewrite `next_prompt.md` for 16 only if every 15 criterion is met; otherwise
leave a concrete 15 continuation. Commit only task-owned changes locally; do not
push or deploy. Report outcome, verification, limits and commit hash, then end
with the exact copyable next prompt matching the checked-in file.
