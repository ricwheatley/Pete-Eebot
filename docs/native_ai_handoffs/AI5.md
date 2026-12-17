# AI5 · Mobile and AI usage

Branch `feature/ai5-mobile-usage` from `8ba0e095` (AI4, #213).
Schema 62, configuration, backup format, scheduled jobs, provider defaults,
ChatGPT contracts and coaching authority are unchanged. R5 remains open.

## Decisions

- `cfd4a6f`, `e3c7698`, `26d48c3` add **Account → AI usage**. The browser
  supplies no profile ID. Pete checks the session, operator or owner role,
  view mode and active assignment. Standard view and read-only users have
  no access. The page rejects header credentials and query parameters.
- Use a read-only PostgreSQL snapshot for UTC day, month, seven calendar
  days and the latest 20 requests. Reuse the CLI aggregation, stored prices
  and the same budget calculation that governs admission. Only owners see
  provider status and configured shared budget headroom. They see no other
  profile's request details. No settings change, provider call, prompt,
  image or meal receipt is involved. A failed read displays unavailable.
- `13b93e5` puts Food beside Talk. Home Screen shortcuts open authenticated
  pages. Keep existing sessions and require connectivity. Private pages
  use no-store. No service worker or background write queue. Pending
  action IDs keep their existing receipt lookup paths. A browser's network
  indicator cannot prove a request reached Pete.
- `6588058` exercises recovery into a separate disposable database. Check
  schema compatibility, product references, saved meals, original receipt
  replay, corrected totals, conversation preferences and deletion, profile
  boundaries and held usage. No production credentials or data are needed.

## Evidence and next checks

Local unit and contract suite passed (2,330). Seven PostgreSQL tests passed
across `test_ai_usage.py`, `test_ai5_usage.py` and `test_ai5_restore.py`.
The committed rehearsal uses CREATE DATABASE from a closed template.
The same assertions passed locally using a PostgreSQL 15 custom-format
dump piped through memory and restored into a fresh test database.
Local Chromium checks with synthetic accounts covered 320–1280 px,
landscape, loss of connectivity, request details, Talk, camera and library
file inputs, interrupted receipts, corrections and catalogue versions.

After review, follow the [AI5 runbook](../native_ai_server.md#ai5-mobile-and-usage).
Record real iPhone and VoiceOver results, actual build, recovery evidence
and any separately authorised provider test. Keep live acceptance open
until those checks pass. Never paste private messages, tokens or photos
into the release record.
