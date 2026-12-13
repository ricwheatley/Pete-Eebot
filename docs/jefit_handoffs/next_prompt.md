In ricwheatley/Pete-Eebot, deliver J02 only. Inspect Git state, origin
and applicable AGENTS.md. Preserve unrelated work. Fetch delivery/J01
from origin. Verify the tip matches the remote, has sole parent
79405e1393446cbe4f8f397a8892a7ef9472fae5
and changes only docs/jefit_handoffs/next_prompt.md. Compare the fetched
prompt with this one. Stop and report any mismatch. Check subsequent main
changes and start a fresh delivery/J02 branch from the verified tip.

Read docs/jefit_delivery_plan.md, the JEFIT index, planning and J01 records,
docs/jefit_rest_contract_v1.md, docs/jefit-mcp.md, docs/testing.md,
docs/schema_management.md, W06 and the profile authority, provider connection,
profile command and Wger evidence contracts. Inspect pete_e/domain/provider_connection.py,
application/provider_connections.py and infrastructure/connection_credentials.py,
connection_repository.py and command_target_repository.py under pete_e,
composition, registry migrations, .env.sample and relevant tests.

Deliver the J02 read-only connection only. Extend registry constraints,
protected credentials, lifecycle and retained command selection. Allow only
GET on the fixed JEFIT HTTPS API origin with a protected read-only personal
access token. Reject redirects, other hosts and non-GET requests. No password
login, token exposure, global fallback or remote writes. Correct the sample
and resolve the three baseline settings failures recorded in J01.

Prove same-account rotation, active leases, revocation, default changes,
wrong-owner denial and overlapping profile isolation. Pin verified identity
and reject conflicts. Empty reads cannot establish ownership. J01 is offline
only. Keep unverified connections inactive and live sync off by default.
Preserve all J01 gates, Wger restrictions, history and retry protections.
JEFIT controls strength training. Pete records completed workouts only.

Use synthetic offline tests and guarded disposable PostgreSQL. No live
provider access, real data or credentials, messages, merge, deployment or
production migration. Use new manifest revisions for schema changes, preserve
checksums and prove clean and retained upgrades. Run focused and applicable
testing lanes, review the diff and report passed, failed and unrun checks.

Follow the plan’s two-commit closeout. Update contracts, plan, index and J02
record with evidence. Commit task-owned work first, then commit only the
next prompt pinning that full SHA. Push the delivery branch normally,
verify its remote tip, parent and prompt-only diff, report both hashes
and return the complete checked-in prompt. Continue J02 if blocked.
Stop before J03.
