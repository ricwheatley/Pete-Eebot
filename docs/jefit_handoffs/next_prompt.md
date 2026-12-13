In ricwheatley/Pete-Eebot, deliver J06 only. Inspect Git state, origin
and applicable AGENTS.md. Preserve unrelated work. Fetch delivery/J05
from origin. Verify the tip matches the remote, has sole parent
33782f93d7087ba8b64c07382894bf603742f337
and changes only docs/jefit_handoffs/next_prompt.md. Compare the fetched
prompt with this one. Stop and report any mismatch. Check subsequent main
changes and start a fresh delivery/J06 branch from the verified tip.

Read docs/jefit_delivery_plan.md, the JEFIT index, planning and J01–J05
records, docs/jefit_rest_contract_v1.md, docs/jefit_evidence_contracts.md,
docs/jefit-mcp.md, docs/plan_generation_context.md, docs/testing.md,
docs/schema_management.md, W06, profile authority, provider connection,
profile command, Wger export, evidence and scoped strength contracts,
operator and recovery runbooks. Inspect pete_e/application/profile_workouts.py,
api_services.py, plan_generation_context.py, composition, orchestrator,
services, domain/daily_sync.py, DI, CLI, API, jobs, scheduled commands,
source leases, retained targets, receipts, journals, imports, revisions,
snapshot consumers, schema probes, manifest, fixtures and relevant tests.

Prepare and verify the source switch offline only. Define a per-profile
cutover instant and source timezone. Read eligible Wger history before
the boundary and eligible JEFIT history afterwards. Keep overlaps separate
for review. No destructive migration or fallback on outage. Rehearse on
disposable data with a backup, pending-operation inventory, drained workers,
tested rollback and explicit operator checklist.

For synthetically switched profiles remove mandatory Wger construction
and sync from daily jobs, Sunday review, repair, CLI, API and scheduled
command paths. Disable strength generation, adjustments, exports and
replacements there. Never redirect or replay retained commands across
the boundary. Prove a full cycle without Wger credentials, strength
prescriptions or outbound mutations. Verify running, health, nutrition
and reporting. Rollback must preserve new evidence and never implicitly
resume remote writes. Preserve unswitched behavior and Wger restrictions.

J01–J05 are offline only. Preserve verification gates, protected read-only
access, inactive unverified sources, retained authority, history, journals,
receipts and v1/v2 interpretation. All actual JEFIT observations remain
withheld. No inference from audit pointers or attempts. Use synthetic
proofs only. JEFIT controls strength training. Pete records completed
workouts only. Keep live sync and production schedules disabled. Actual
activation requires separate verification and an operator decision.

Use synthetic offline tests and guarded disposable PostgreSQL. No real
data or credentials, live provider access, messages, actual cutover,
merge, deployment or production migration. For schema changes use new
manifest revisions, preserve checksums and prove clean and populated
upgrades. Run focused and applicable testing lanes, review the diff
and report passed, failed and unrun checks.

Follow the plan’s two-commit closeout. Update contracts, operator guidance,
plan, index and J06 record with evidence. Commit task-owned work first,
then commit only the next prompt pinning that full SHA. Push the delivery
branch normally, verify its remote tip, parent and prompt-only diff,
report both hashes and return the complete checked-in prompt. Continue
J06 if blocked. Stop before J07. Do not authorize retirement without
verified cutover and a reviewed rollback window.
