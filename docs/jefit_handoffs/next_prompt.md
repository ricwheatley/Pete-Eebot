In ricwheatley/Pete-Eebot, deliver J04 only. Inspect Git state, origin
and applicable AGENTS.md. Preserve unrelated work. Fetch delivery/J03
from origin. Verify the tip matches the remote, has sole parent
1dcc3d5ebe085638855386e8e383434c3db67b82
and changes only docs/jefit_handoffs/next_prompt.md. Compare the fetched
prompt with this one. Stop and report any mismatch. Check subsequent main
changes and start a fresh delivery/J04 branch from the verified tip.

Read docs/jefit_delivery_plan.md, the JEFIT index, planning and J01–J03
records, docs/jefit_rest_contract_v1.md, docs/jefit_evidence_contracts.md,
docs/jefit-mcp.md, docs/testing.md, docs/schema_management.md, W06 and
the profile authority, provider connection, profile command, Wger export
and evidence contracts. Inspect pete_e/domain/daily_sync.py, composition,
J02 binding, credentials, leases, command targets and receipts, J03 evidence
domain, repository and migration, Wger ingestion, schema probes, manifest,
fixtures and relevant tests under pete_e and tests.

Deliver J04 import, backfill and reconciliation only. Wire the bound reader
into daily sync, composition and retained command receipts offline. Support
bounded initial backfill, explicit source-local date ranges and configurable
seven-day daily and 30-day weekly overlaps subject to J01 gates. Validate
every page and window. Respect account limits, wait at least Retry-After
on 429, bound retries and retry 5xx at most once. Stop on access errors.
Treat a lapsed subscription as unavailable coverage.

Prove idempotence under retries, concurrent imports, moves and corrections.
Exact command replay returns its receipt without refetch or republication.
Preserve revisions and flag uncertainty for partial reads, hidden logs,
cache lag and missing sessions. Require positive deletion evidence. Test
disconnects, time boundaries and partial failure isolation. J03 audit
pointers cannot prove ordering, completion, freshness or coverage.

J01–J03 are offline only. Preserve every verification gate, protected
read-only access, inactive unverified sources, retained command authority,
Wger restrictions, history, journals and receipts. Keep live sync and
production schedules disabled. JEFIT controls strength training. Pete
records completed workouts only. Never infer ownership or completion.

Use synthetic offline tests and guarded disposable PostgreSQL. No live
provider access, real data or credentials, messages, merge, deployment or
production migration. For schema changes use new manifest revisions,
preserve checksums and prove clean and populated upgrades. Run focused
and applicable testing lanes, review the diff and report passed, failed
and unrun checks.

Follow the plan’s two-commit closeout. Update contracts, plan, index and J04
record with evidence. Commit task-owned work first, then commit only the
next prompt pinning that full SHA. Push the delivery branch normally,
verify its remote tip, parent and prompt-only diff, report both hashes
and return the complete checked-in prompt. Continue J04 if blocked.
Stop before J05.
