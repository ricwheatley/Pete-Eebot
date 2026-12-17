# AI1 handoff

Branch `feature/native-ai-foundation` from `8e58bdbf`. Review the
[decision](../native_ai.md) and [server runbook](../native_ai_server.md).
Leave R5 #206 open. No production operations, API keys or paid inference.

- `d7a7de4` adds the contracts, shared spending gate and revision 58.
- `b1f8c15` locks Pillow 13.0.0. Targeted uv 0.13.4 update, no other
  resolution changes. Two clean frozen Python 3.12 installs had matching
  distribution versions. Lock check and pip check passed. pip-audit
  reported no known vulnerabilities, excluding the unpublished app.
- `31b59f2` adds the disabled provider, local diagnostics, estimation
  contract and the optional application-owned daily nutrition read.
- Local proof includes synthetic provider responses, app startup, wheel
  installation, unit/contract regressions, migration and restore tests,
  concurrent PostgreSQL admission and two-profile real nutrition reads.
  Consult the branch checks for the latest full matrix.
- No native UI, persisted conversations or AI writes yet. No live model,
  server upgrade, restore of a real deployment or device acceptance tested.
  A new chat can resume from this file. Do not merge without approval.

## Suggested next prompt

Continue native Pete AI2 from the AI1 branch tip if unmerged, otherwise
from freshly fetched GitHub main on a dedicated branch. Leave R5 open.
Read docs/native_ai.md and the AI1 handoff. Build the first mobile Food
slice using existing browser permissions, profile ownership and
NutritionService. Start with editable saved breakfast and lunch, one-tap
immutable consumption, receipt reconciliation, today's totals and
revision-safe corrections. Keep this usable with AI disabled. Test two
profiles and concurrent or lost submissions on disposable PostgreSQL.
Keep all providers mocked. Do not merge, deploy or change live credentials.
