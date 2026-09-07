Implement **13a: Profile-owned connections and ingestion sources** from
`docs/refactor_delivery_plan.md` in this repository. Stop after 13a.

Read applicable AGENTS.md instructions, the full working plan,
`docs/refactor_handoffs/README.md`, handoffs `12.md`, `W01.md` and `W02.md`,
`docs/profile_authority_contracts.md`, `docs/wger_payload_outcome_contracts.md`,
`docs/exercise_performance_contracts.md`, `docs/testing.md` and
`docs/schema_management.md` first. Inspect Git state and actual callers;
preserve unrelated work and deliverable 12's authority gates and explicitly
unavailable profile strength responses.

Implement durable profile-owned connection/source identity and client selection
for Withings, Dropbox HealthAutoExport and Wger. Inspect composition, provider
clients, token storage/rotation, daily sync, Apple ingestion folders/checkpoints,
CLI/application entry points, DAL methods and migration contracts. Bind existing
configured sources explicitly through a supported transition; do not infer
historical ownership or resolve a changing default on every ingest. Credentials
can rotate without changing identity. Scoped failures must not fall back to
unrelated global credentials or another/null owner. Resolve and document account
cardinality, identity discovery, timezone binding, disconnect/reconnect and
retention policies; reject unsupported sharing and silent rebinding.

W01 established API v2, the checked-in 2.5.0 schema and pinned upstream 2.5 source;
deployed release and computed behavior remain unverified. Exercise UUIDs identify
catalog exercises across installations; integer resource IDs are installation/
table scoped. Names, translations, dates and visible public routines are not
ownership. W02 added UUID catalog rules and canonical validation, with unknown-only
production seeds; existing plans/provider output retain repetition behavior.
Omission reasons and repetition-window coverage are transient, not durable scoped
evidence or proof of zero activity. Preserve these contracts.

Keep second-account Wger execution disabled until 13a/13b/14 selection, export,
reconciliation and consumer gates pass. 13b retains remote export/replacement
ownership; 14/15 retain evidence ownership, historical provenance review and
scoped derived facts. Do not change provider output/coaching algorithms or start
W03/W04/W05. The coordinator already runs; evidence wiring and prescription
propagation remain in 17b. Do not mutate live provider accounts.

Run meaningful checks under `docs/testing.md`. For persistence changes use the
authoritative migration runner and disposable PostgreSQL; prove retained data,
constraints, idempotency, overlapping profiles/sources, changed/deactivated
defaults, credential rotation, reconnects and failure/retry isolation. Review the
final diff, update domain references and the working plan, write
`docs/refactor_handoffs/13a.md` with exact results, limits, unresolved choices and
prerequisite conclusions, and update the handoff index. Rewrite `next_prompt.md`
for 13b if complete, otherwise leave a 13a continuation.

Commit only task-owned code, tests, documentation and handoff locally. Do not push
or deploy. Report outcome, verification, limits and commit hash, then end with the
exact copyable next prompt matching the checked-in file.
