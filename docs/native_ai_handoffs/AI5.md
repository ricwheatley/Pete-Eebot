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

## Navigation follow-up after #215

On the phone, Food loaded over mobile data, both synthetic sizes reached
Pete and the previously unsuccessful photo worked. The signed-out loopback
checks were fast. Neither check measures authenticated navigation over
Wi-Fi. The earlier zero-byte HTTP 400 responses remain unexplained.
Use the [synthetic comparison](../native_ai_server.md#test-the-photo-connection-without-spending-credits)
on the affected connection before changing proxy limits or retrying a meal.

On `feature/console-navigation-latency` from `b0ed916`, gzip applies only
to the static mount. Only exact installed asset versions get long-lived
browser caching. Keep private pages uncached and revalidate a restored
console through one shared reload. Tabs show pending navigation without
intercepting the browser or delaying another selection.

A local Chromium run at 390 px with synthetic PostgreSQL data, 180 ms
latency and 125,000 bytes/s download recorded 92,911 → 28,294 bytes for
Food's seven scripts and styles on first visit (Resource Timing transfer
sizes). Repeat visits already reused those files in this browser. Verify
on the phone after release. No configuration, schema or credential changes.

## Trends and connection evidence after #216

Branch `feature/trends-warmup-and-sync-status` from `f21e286b`. Successful
browser login and authenticated Today launch schedule a best-effort history
read after the response. Reuse is local to the running API process, limited
to 16 chart histories for two minutes and keyed by resolved profile and
date range. Each visit rechecks access. Concurrent reads share a fill,
and a failed fill can retry on the next visit. The history never supplies
coaching decisions. Readiness stays live. No browser storage, migration,
scheduled command, credential change or new service is needed.

On a disposable database with 366 synthetic days, Today and repeated
Trends visits used one annual read. Check sign-in, then Trends and its
12-month range, then Account on the phone. Compare [delivery evidence](../runtime_deploy_runbook.md#direct-apple-health-delivery)
against Apple Health uploads. No manual sync, test meal or upload is needed.

### Incremental Trends refresh after #226

Branch `feature/trends-cache-read-timings` from `fecb86b8`. The two-minute
expiry above now applies to the latest seven chart days. Reuse earlier health
rows for up to 30 minutes from the full read, with the same 16-entry bound and
profile checks. Refresh on demand or during existing warmups. The chart reader
replaces the recent window even when rows disappear, and reloads the six days
of context for body age. Strength joins run live for the resolved profile.
Coaching state and daily summary remain independent. No schema or operational
configuration changes. Reverting the application clears the process cache.

A local disposable PostgreSQL check with 105,120 synthetic five-minute step
observations recorded median chart health query and fetch times of 297 ms
for full reads and 8 ms for recent refreshes across three runs each. Hits
skipped this query. These numbers describe that fixture only. Follow the
[phone check](../runtime_deploy_runbook.md#investigate-slow-trends-reads)
to locate the cost on the deployed server.

### Progressive Trends after #227

Branch `feature/progressive-trends-navigation` from `d3e298e3`. The initial
page performs no chart or coaching reads. Independent authenticated requests
load 28 days and the live summary, with separate retries and a login, role and
day check before display. Warmups use 28 days plus rolling context. Larger
ranges reuse the existing bounded cache. The full server-rendered report stays
available at `/console/trends?view=full`. No schema, credential, scheduling or
deployment changes. Revert the application to roll back.

Owner diagnostics start on menu tap and retain interrupted attempts, download
times and chart draw time. Local mobile Chromium and disposable PostgreSQL
checks covered delayed sections, range changes, retries and leaving mid-load.
Use the [phone check](../runtime_deploy_runbook.md#investigate-slow-trends-reads)
to verify iPhone timing on both networks. The local checks cannot establish
the cause of a home Wi-Fi delay.

### Live coaching summary after #229

Branch `feature/trends-coach-health-query` from `bbcd33d4`. Trends and Today
resolve the profile once per snapshot. One request-local reader supplies the
35-day coaching window and today's fallback values, including scoped strength.
The shared decision engine still checks workouts, plan quality and stale
observations on every visit. Keep chart caching independent of readiness.
The console skips the six extra days for body age and the separate nutrition
and goal sections of the full coach response. API, reports and chart callers
keep their complete reads.

Only resting heart rate and HRV from `DailyMetric` feed this calculation.
Filter before ranking observations, then check for any observation on each
local date using the existing profile/date index. A step-only day still
counts towards the completeness denominator. If coaching starts consuming
another Apple metric, extend this filter and the parity test together.

On disposable PostgreSQL, a year of seven five-minute series plus daily
resting heart rate and HRV gave 736,570 synthetic observations. With
`ANALYZE` statistics, `EXPLAIN (ANALYZE, BUFFERS)` showed 81,737 rows at the
Apple window function and two disk sorts before the change. The new plan
ranked 70 rows, made 35 index-only date probes and avoided those disk sorts.
Median query and fetch time across nine runs fell from 209 to 16 ms.
Median service time for the old coach and daily calls together versus the
new snapshot fell from 286 to 39 ms across nine runs after a warmup. These
figures exclude the browser and network. Use the
[phone check](../runtime_deploy_runbook.md#investigate-slow-trends-reads)
after deployment. No migration, credentials or scheduler changes. Reverting
the application restores the previous read path.

## User view and Plan follow-up to #217

The old owner switch simulated a read-only account. Existing selections
stay read-only and now say **Read-only preview**. After release, turn on
**Account → User view** once to switch to everyday use. Check the Food
camera, the **Pete** tab and all three connection rows. Turn User view off for Tools,
including the read-only preview. Actual read-only accounts keep their
permissions. No migration or server configuration change is needed.

On Plan, open **Session targets** under Next seven days. Its label and
arrow have separate columns. Only numbered exercises reserve space for
a number. Checked all three views in Chromium at widths of 320, 390,
430 and 1024 CSS pixels with synthetic data. Verify on the phone after release.

### Today artwork

`feature/pete-gym-poses` replaces the landscape beside the greeting with
eight packaged WebP illustrations. Each visit selects one pose locally.
The browser saves only the last displayed asset URL to avoid an immediate
repeat. If storage is blocked, random selection still works. With scripting
disabled the full dashboard shows the curl. No runtime AI, server
configuration or database changes are needed.

After release, open Today, switch days, visit Plan and return to Today.
Check that the pose stays put while switching days and changes on return.

### Single snacks and AI costs

`feature/food-snacks-and-ai-costs` starts at `320e3a46`. Food and explicit
Pete food requests share one estimation instruction for photographs and
text. Use a typical serving when identifiable, record assumptions and
preserve low-confidence and empty-result rejection. No catalogue values
are inferred as verified. Mocks exercise acceptance, calorie calculation,
replay and rejection. Actual model recognition still needs a phone check.

Separate reported estimates, unresolved reservations and the amount
required to start a request. Unexpected HTTP statuses log only the status
and local request ID. No changes to limits, retries, profile permissions,
migrations or feature defaults. See the [chat switch](../native_ai_server.md#ai3-talk)
and [holds](../native_ai_server.md#interpreting-budget-holds).

### Pete on the iPhone Home Screen

`feature/pete-mobile-viewport` starts at `a81710ea`. On the installed
iOS chat page, anchor the tray to the same container as the composer.
If the reported page height falls short of the full screen by one top
safe area at full width, restore that height. Keep the home indicator
padding. Recheck after rotation and when the header inset settles.
Browser tabs and other pages keep the shared layout.

Run `node --test tests/browser/talk_viewport.test.cjs`. The local browser
check simulated the reported gap in Chromium. After release open Pete
from the iPhone Home Screen, check the tray before typing, open and close
the keyboard, rotate, then switch to Food and back. No AI call or server
configuration change is needed for this check.
