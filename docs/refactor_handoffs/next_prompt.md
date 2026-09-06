Implement **W02: Exercise performance metadata and validation** from
`docs/refactor_delivery_plan.md` in this repository. Stop after W02.

Read applicable AGENTS.md instructions, the full working plan,
`docs/refactor_handoffs/README.md`, `docs/refactor_handoffs/12.md`,
`docs/refactor_handoffs/W01.md`, `docs/profile_authority_contracts.md`,
`docs/wger_payload_outcome_contracts.md`, and
`docs/wger_prescription_correctness_roadmap.md` first. Inspect Git state and
actual callers; preserve unrelated work. Keep deliverable 12's authority gates
and explicitly unavailable profile strength responses intact.

Define explicit exercise performance kind, canonical units, laterality and
repetition interpretation, linked by stable catalog identity rather than display
name. Inspect exercise entities, catalog/programming metadata and seeds,
`pete_e/domain/prescription_validation.py`, `schedule_rules.py`, plan/payload
mappers, Wger import/export services, DAL methods, migrations and all consumers.
Add meaningful metadata and validation tests covering weighted repetitions,
bodyweight repetitions, duration holds in seconds, weighted holds, time-based
activity, bilateral, unilateral/per-side and alternating-side interpretation.
Document compatibility defaults, unknown metadata and unsupported outcomes so
14/15 cannot treat missing or skipped evidence as zero activity.

W01 established API v2 with the checked-in 2.5.0 schema and pinned upstream 2.5
source; the deployed release and computed provider behavior remain unverified.
Exercise UUIDs identify catalog exercises across installations; integer resource
IDs are installation/table scoped. Translations, names, routine dates and visible
public routines are not ownership. Current imports skip TIME/DISTANCE and lose
targets/rest/prescription links; export omits explicit units/rounding and does
not implement side semantics. Preserve W01 wire contracts and existing compatible
repetition behavior. Do not infer performance rules from names or fabricate
historical ownership, duration or side evidence.

Do not change provider output, coaching algorithms, implement connection/evidence
ownership migrations, enable multi-account Wger, or mutate live provider accounts.
13a/13b/14 retain connection/export/evidence ownership; W03/W04/W05 retain
equipment, end-to-end performance mapping and rest policies. The coordinator
already runs; evidence wiring and prescription propagation remain in 17b.

Run meaningful checks under `docs/testing.md`; use disposable PostgreSQL and
`docs/schema_management.md` for any persistence/schema changes, including retained
data and idempotent metadata seeding. Review the final diff, update domain
references and the working plan, write `docs/refactor_handoffs/W02.md` with exact
results, limits, unresolved choices and prerequisite conclusions, and update the
handoff index. Rewrite `docs/refactor_handoffs/next_prompt.md` for 13a if W02
completes, or leave a W02 continuation if incomplete.

Commit only task-owned code, tests, documentation and handoff locally. Do not
push or deploy. Report outcome, verification, limits and commit hash, then end
with the exact copyable next prompt matching the checked-in file.
