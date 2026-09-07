Implement **14: Profile-owned Wger evidence and assessment inputs** from
`docs/refactor_delivery_plan.md` in this repository. Stop after 14.

Read applicable AGENTS.md, the full working plan, `docs/refactor_handoffs/README.md`,
handoffs `12.md`, `W01.md`, `W02.md`, `13a.md` and `13b.md`,
`docs/provider_connection_contracts.md`, `docs/wger_export_contracts.md`,
`docs/profile_authority_contracts.md`, `docs/wger_payload_outcome_contracts.md`,
`docs/exercise_performance_contracts.md`, `docs/testing.md` and
`docs/schema_management.md` first. Inspect Git state and actual callers; preserve
unrelated work, 12's authority gates and explicitly unavailable profile strength.

Scope Wger logs/session evidence, remote keys, reconciliation and lift-history
reads to their immutable source connection/profile/installation/account. Empty
imports may replace only their authorized source/window; retain other profiles,
connections and null history. Cover overlapping dates, exercises, set numbers and
remote IDs, moved logs, retries, partial failures and disconnect/default changes.
Carry authoritative scoped evidence into managed strength assessment/calibration
before writing owned results/TMs. Known plan IDs, dates or diagnostic metadata
cannot establish evidence ownership.

Audit already-derived managed results/TMs with ambiguous historical source
provenance and implement/document a safe retention, invalidation or recomputation
policy. Do not infer historical ownership from the newly bound source, current
default, export mappings or routine names. Persist source-owned omission/window
availability and provenance as needed for this deliverable; W02's transient
omissions, all-skipped success and empty repetition windows are not durable scoped
evidence or proof of zero activity. Preserve unknown versus zero load and
unsupported versus unavailable outcomes. 15 retains scoped derived facts, remaining
consumers and the legacy TM eligibility policy.

13a provides immutable lifetime provider/profile bindings, protected rotating
credentials and source leases. Wger identity is operator-attested numeric account
ID plus installation UUID/canonical URL; automatic discovery and deployed behavior
remain unverified. Sharing, transfer, silent rebinding and installation replacement
are unsupported. Only the immutable legacy Wger slot executes. Keep additional
accounts disabled until every applicable selection/export/reconciliation/consumer
gate passes, including after disconnects/default changes. Failures must never use
global credentials or another/null owner.

13b provides owner-selected export, immutable intents/request journals, acknowledged
installation/table-scoped mappings, frozen exercise UUID checks, verified promotion
and owned cleanup. Null plans cannot export; old `wger_export_log` rows are retained
without authority and its unscoped DAL ports are retired. Preserve equal-payload
pointer correctness, source/plan leases, fixed-key retries and exact-ID recovery.
Unknown unacknowledged routine/custom-catalog creates require provenance review;
never adopt by name/visible ID or repeat an unsafe POST. Export ownership does not
attribute historical workout evidence. Preserve its PostgreSQL/provider contracts.

Inspect `domain/wger_workouts.py`, `infrastructure/wger_workout_ingestor.py`,
`infrastructure/postgres_dal.py::reconcile_wger_logs` and `load_lift_log`,
`application/wger_workout_sync.py`, `application/strength_test.py`, progression and
calibration callers, provider/credential repositories, composition, CLI/web/
orchestrator consumers and migration contracts. Preserve API v2, the checked-in
2.5.0 schema and pinned upstream 2.5 baseline. Exercise UUIDs are catalog identity
across installations; integer resource IDs are installation/table scoped. W02
production rules remain unknown-only; repetition behavior is unchanged. Do not
start 15, W03/W04/W05 or change coaching/provider-output algorithms. Coordinator
evidence wiring and prescription propagation remain in 17b. Do not mutate live
provider accounts.

Run meaningful checks under `docs/testing.md`. Persistence changes require the
authoritative migration runner and disposable PostgreSQL proof of retained data,
constraints, idempotency, overlapping profiles/connections, scoped empty-window
deletes, lifecycle/default changes and failure/retry isolation. Distinguish mocked
provider contracts from live verification. Review the final diff, update domain
references and the working plan, write `docs/refactor_handoffs/14.md` with exact
results, limits, historical-provenance decisions and prerequisite conclusions, and
update the index. Rewrite `next_prompt.md` for 15 if complete; otherwise leave a
14 continuation.

Commit only task-owned code, tests, documentation and handoff locally. Do not push
or deploy. Report outcome, verification, limits and commit hash, then end with the
exact copyable next prompt matching the checked-in file.
