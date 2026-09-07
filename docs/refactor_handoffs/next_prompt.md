Implement **13b: Connection-owned Wger export and replacement** from
`docs/refactor_delivery_plan.md` in this repository. Stop after 13b.

Read applicable AGENTS.md, the full working plan, `docs/refactor_handoffs/README.md`,
handoffs `12.md`, `W01.md`, `W02.md` and `13a.md`,
`docs/provider_connection_contracts.md`, `docs/profile_authority_contracts.md`,
`docs/wger_payload_outcome_contracts.md`, `docs/exercise_performance_contracts.md`,
`docs/testing.md` and `docs/schema_management.md` first. Inspect Git state and actual
callers; preserve unrelated work, 12's authority gates and explicitly unavailable
profile strength responses.

Use authoritative plan ownership to select the export connection. Implement durable
connection/installation/account-owned remote mappings, export intents and retry
state; isolate replacement, cleanup and idempotency. Names, dates and visible public
routines do not authorize remote reuse or deletion. Equal payloads must not retain
stale routine mappings. Cover staging, verification, promotion, cleanup, ledger
failures and lost responses without guessing ownership or blindly repeating unsafe
remote writes. Resolve the existing null-plan/export-history transition explicitly;
do not infer historical ownership from the newly bound source or current default.

13a provides immutable provider/profile bindings, protected credential files,
source leases and an explicit configured-source transition. One lifetime connection
per provider/profile is supported; sharing, transfer and silent rebinding are
unsupported. Wger identity is operator-attested numeric account ID plus installation
UUID/canonical URL; automatic account discovery and deployed behavior remain
unverified. Only the immutable legacy Wger slot can execute. Keep additional-account
execution disabled until 13a/13b/14 selection, export, reconciliation and consumer
gates pass, including after disconnects/default changes. Credentials may rotate
without changing identity; failures must never fall back to global credentials or
another/null owner.

Inspect `application/provider_connections.py`, `application/composition.py`,
`application/services.py::WgerExportService`, `wger_week_replacement.py`,
`wger_sender.py`, provider clients, connection/credential repositories, DAL export
persistence, CLI/web/orchestrator callers and migration contracts. Prove two profiles
exporting the same week cannot share/delete remote objects; retry keys and mappings
must retain connection, server and resource identity across partial failures.

Preserve API v2 / checked-in 2.5.0 / pinned upstream 2.5 contracts. Exercise UUIDs are
catalog identity across installations; integer resource IDs are installation/table
scoped. W02 production rules remain unknown-only; repetition behavior is unchanged.
Omissions/window coverage remain transient, not durable scoped evidence or proof of
zero activity. 14/15 retain evidence ownership, historical provenance review and
scoped derived facts. Do not change provider output/coaching algorithms or start
W03/W04/W05. Coordinator evidence wiring and prescription propagation remain in
17b. Do not mutate live provider accounts.

Run meaningful checks under `docs/testing.md`. Persistence changes require the
authoritative migration runner and disposable PostgreSQL proof of retained data,
constraints, idempotency, overlapping profiles/connections, changed/deactivated
defaults, disconnect/reconnect, credential rotation and failure/retry isolation.
Distinguish mocked provider contracts from live verification. Review the final diff,
update domain references and the working plan, write `docs/refactor_handoffs/13b.md`
with exact results, limits, unresolved choices and prerequisite conclusions, and
update the index. Rewrite `next_prompt.md` for 14 if complete, otherwise leave a
13b continuation.

Commit only task-owned code, tests, documentation and handoff locally. Do not push
or deploy. Report outcome, verification, limits and commit hash, then end with the
exact copyable next prompt matching the checked-in file.
