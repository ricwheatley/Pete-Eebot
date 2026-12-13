Continue **17a: Versioned coaching context** in `docs/refactor_delivery_plan.md`.
Stop after 17a. Do not start 17b, 18 or W03/W04/W05.

Read applicable AGENTS.md, the full plan, the handoff index and handoffs 12,
W02, 13a, 13b, 14, all of 15 including its dated completion, and 16. Read
`docs/plan_generation_context.md`, `docs/profile_command_contracts.md`,
`docs/profile_authority_contracts.md`, `docs/provider_connection_contracts.md`,
`docs/wger_export_contracts.md`, `docs/wger_evidence_contracts.md`,
`docs/scoped_strength_facts.md`, `docs/strength_completion_contracts.md`,
`docs/wger_payload_outcome_contracts.md`, `docs/exercise_performance_contracts.md`,
`docs/strength_programme_episodes.md`, `docs/testing.md` and `docs/schema_management.md`.
Inspect Git state, both plan_generation_context modules, application/services.py,
domain/unified_load_coordinator.py, production composition and all generation
callers. Preserve unrelated work and completed gates.

Evolve the immutable context into a versioned snapshot with tested identity,
observation cutoff and zone, authorized ownership and source provenance,
coherent windows, freshness, availability, capability, confidence and compatibility.
Distinguish unavailable inputs from measured zero. Provide reproducible serialization
and diagnostics that cannot grant authority. Migrate every generation route directly
or through an explicit adapter with one discovery policy. Document deferred Goal
Portfolio, Athlete Model/State, Session and prescription/outcome work. Leave
coordinator evidence wiring and prescription propagation to 17b.

Preserve 16's retained actor, profile, local day, plan, sources and recipients,
live authorization, retries, delivery receipts and cross-worker locks. Never
redirect on lifecycle or default changes. Preserve 15's leased scoped facts,
compatible volume proxies, seven-day operational freshness, revision-based
historical eligibility and managed reassessment for changed inputs only.
Exact import retries do not refresh evidence. Unknown load and empty repetitions
are not zero. No scoped failure may use global facts. No persisted profile may
use null-owned maxima. Missing owned maxima block both loaded generators and
owned target repair rejects before sync. Add no bootstrap or repair exemptions.
Retain exact operator reports, grants, correction pointers, scoped unlocks,
quarantined history and episode prescriptions. Never infer completion or ownership.

Preserve 13a/13b/14 credentials, leases, import revisions, omissions, coverage,
moved IDs, catalog UUID checks, journals, pointers and exact-ID recovery.
Only the immutable operator-attested legacy Wger slot executes. Keep additional
accounts disabled, API v2, schema 2.5.0, upstream 2.5, unknown-only performance
rules and repetition/provider-output algorithms. Do not mutate live accounts.

Run meaningful checks under docs/testing.md. Use disposable PostgreSQL for
ownership and integration proof. Persistence changes require the authoritative
runner, retention, constraints, isolation and retry tests. Preserve applied SQL
and checksums through `20260910_explicit_profile_commands`. Distinguish synthetic
evidence from live proof. Review the diff, update domain references, plan and
handoff index, create dated `docs/refactor_handoffs/17a.md` and replace
`next_prompt.md` for the next unmet deliverable. Commit only task-owned changes
locally. Do not push or deploy. Report outcome, checks, limits and commit hash,
then end with the exact copyable next prompt matching the checked-in file.
