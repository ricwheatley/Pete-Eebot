In ricwheatley/Pete-Eebot, deliver J03 only. Inspect Git state, origin
and applicable AGENTS.md. Preserve unrelated work. Fetch delivery/J02
from origin. Verify the tip matches the remote, has sole parent
ac99fdca8ac28ce616d575abfc5c0de4dabe2e65
and changes only docs/jefit_handoffs/next_prompt.md. Compare the fetched
prompt with this one. Stop and report any mismatch. Check subsequent main
changes and start a fresh delivery/J03 branch from the verified tip.

Read docs/jefit_delivery_plan.md, the JEFIT index, planning, J01 and J02
records, docs/jefit_rest_contract_v1.md, docs/jefit-mcp.md, docs/testing.md,
docs/schema_management.md, W06 and the profile authority, provider connection,
profile command, Wger export and evidence contracts. Inspect the J02 registry,
credential, lease and command paths, Wger evidence domain and repository,
migrations, manifest, schema probes, fixtures and relevant tests under
pete_e and tests.

Deliver J03 workout evidence storage and revisions only. Design profile-owned
imports, sessions, exercise logs, individual sets, exercise references,
immutable observations and current pointers. Separate provider evidence
from a shared workout read model. Scope keys by source, resource type and
parent where required. Retain source timestamps, original audit fields,
units, omissions and coverage under documented access and retention rules.
Keep ambiguous observations separate. Preserve corrections and retries.
Prove foreign keys reject mixed owners, colliding local IDs remain distinct,
edits retain prior revisions and a failed transaction cannot publish part
of a session. Document recovery without destructive reset.

J01 and J02 are offline only. Preserve every verification gate, protected
read-only access, inactive unverified sources, retained command authority,
Wger restrictions, history, journals and receipts. Keep live sync disabled.
JEFIT controls strength training. Pete records completed workouts only.
Do not infer completion, deletion, coverage or ownership from absent data.

Use synthetic offline tests and guarded disposable PostgreSQL. No live
provider access, real data or credentials, messages, merge, deployment or
production migration. Use new manifest revisions, preserve checksums and
prove clean and populated upgrades with Wger history, journals and receipts
unchanged. Run focused and applicable testing lanes, review the diff and
report passed, failed and unrun checks.

Follow the plan’s two-commit closeout. Update contracts, plan, index and J03
record with evidence. Commit task-owned work first, then commit only the
next prompt pinning that full SHA. Push the delivery branch normally,
verify its remote tip, parent and prompt-only diff, report both hashes
and return the complete checked-in prompt. Continue J03 if blocked.
Stop before J04.
