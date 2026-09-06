Implement **W01: Characterize Wger payload and outcome behaviour** from
`docs/refactor_delivery_plan.md` in this repository. Stop after W01.

Read applicable AGENTS.md instructions, the full working plan,
`docs/refactor_handoffs/README.md`, `docs/refactor_handoffs/12.md`,
`docs/profile_authority_contracts.md`, and
`docs/wger_prescription_correctness_roadmap.md` first. Inspect Git state and
actual callers; preserve unrelated work. Deliverable 12 closed exposed workout
reads and restricted global commands/reports. Keep those authority gates and
explicitly unavailable profile strength responses intact.

Characterize the supported Wger API/version for exercise identity, routines,
sets, units, rest, logging and imported outcomes. Inspect
`pete_e/infrastructure/wger_client.py`, `wger_workout_ingestor.py`,
`pete_e/domain/wger_workouts.py`, `pete_e/application/services.py`,
`wger_sender.py`, `wger_week_replacement.py`, relevant DAL reconciliation/export
methods, and existing tests/fixtures. Search for all consumers.

Add meaningful fixtures and contract tests establishing current payload and
outcome behaviour, remote-ID uniqueness boundaries, import omissions and export
mismatches. Record evidence needed by W02 performance metadata and 13a/13b/14
connection/export/evidence ownership. Identify the supported API/version from
evidence; explicitly record anything unverified. Distinguish provider-documented,
locally tested and live-verified behaviour. Do not change provider output,
coaching algorithms, implement ownership migrations, enable multi-account Wger,
or mutate live provider accounts. The coordinator already runs; evidence wiring
and prescription propagation remain in 17b.

Run meaningful checks under `docs/testing.md`; use disposable PostgreSQL if
persistence behaviour changes. Review the final diff, update domain references
and the working plan, write `docs/refactor_handoffs/W01.md` with exact results,
limits, unresolved choices and prerequisite conclusions, and update the handoff
index. Rewrite `docs/refactor_handoffs/next_prompt.md` for W02 if W01 completes,
or leave a W01 continuation if incomplete.

Commit only task-owned code, tests, documentation and handoff locally. Do not
push or deploy. Report outcome, verification, limits and commit hash, then end
with the exact copyable next prompt matching the checked-in file.
