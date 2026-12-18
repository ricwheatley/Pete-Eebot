# AI2 · Food diary

Branch `feature/native-food` from AI1 `263594b`, which includes main
`8e58bdbf`. [AI1 #208](https://github.com/ricwheatley/Pete-Eebot/pull/208)
and R5 #206 were open when work started. Review AI1 first. No release,
paid requests or changes to production credentials.

## What changed

- `50e4741` adds revision 59, versioned saved meals, receipt reconciliation
  and optimistic corrections. The existing NutritionService and DAL remain
  responsible for validation, deduplication, calories and totals. The same
  transaction writes the entry, reads it back and inserts the receipt.
  The handler returns only after commit. Keep both tables together on restore.
- `a08fa97` adds the Food tab at `/console/food` for operators and owners.
  The existing Nutrition page remains available, including for read-only
  users. Each request resolves an active persisted profile. A stale tab
  cannot submit against a newly selected profile. Browser sessions, role
  restrictions, CSRF and command limits still apply.
- `4008e1c` adds optional photo, library, description and ingredient
  estimates. Both policy flags, an allowed profile, an explicit nutrition
  route, private credential and budget are required. See the
  [activation steps](../native_ai_server.md#ai2-food-activation).

## Everyday behaviour

Set up breakfast and lunch once with quantities, units and whole-meal
macros. An optional calorie override takes precedence over Pete's formula.
Saving replaces the template for future meals. Each slot supports one
quick log per profile-local day, including across devices. Use **Add a
meal** for an intentional second helping. Adding more slots only requires
application and interface changes.

Review or correct earlier entries with the calendar. **Halve meal** scales
portions, macros and any calorie override. Otherwise adjust totals manually
or request an estimate after changing ingredients. Existing entry IDs
survive corrections. Native edits retain previous values. An edit from
another channel changes the revision, so Food hides outdated portions.
A diary day shows the latest 100 entries, with totals over all entries.

Only a pending event UUID is stored in session storage under a scoped key.
A lost response triggers a receipt lookup on reload or **Check receipt**.
There is no automatic write retry. After an interrupted estimate, allow up
to two minutes for a result. An expired analysis cannot create an entry.
A deterministic provider admission ID prevents duplicate requests for one
event. No database transaction spans a provider call.

An identified meal of medium or high confidence logs immediately. Other
results require more information. Pete sums estimated portion macros and
calculates calories locally. Nutrition estimates and manual overrides have
no verified product status. Photo selection compresses to JPEG in memory,
then the server validates and re-encodes it. Receipts retain the portions,
estimate, assumptions and request reference. Never store a photograph.

## Evidence and remaining checks

The guarded PostgreSQL tests cover revision 58 upgrade, versions, stale
edits, concurrent submissions, rollback, assignment changes, CSRF,
read-only restrictions, an in-flight analysis and synthetic provider
responses. Automated headless Chromium checks against a disposable server
exercised 320–1280 px layouts, saving, a lost response after commit,
reconciliation, a half-portion correction, previous-day navigation,
ingredient estimation, manual override, text and a synthetic file upload.
The browser harness was local. See GitHub checks for repeatable CI results.

Pending work includes physical iPhone and HEIC compatibility, actual model
quality, current provider data handling, a private restore rehearsal,
verified product matching and conversational corrections. No Tesco API or
web lookup is assumed. See [decision and delivery order](../native_ai.md).

## Suggested next prompt

Continue native Pete from the latest AI2 tip if unmerged, otherwise fetch
GitHub main and start a dedicated branch. Read docs/native_ai.md and this
handoff. Keep R5 separate. Extend Food with reusable profile-scoped
product labels and deterministic portion recalculation. Prioritise verified
Tesco and regular branded data supplied by the user, dated provenance,
manual overrides and immutable consumption snapshots. Use only synthetic
fixtures. Then connect these operations to AI3 Talk with explicit intent,
revision-safe corrections, bounded history and deletion controls. Preserve
MCP confirmations and JEFIT authority. No paid calls, merge or deployment.

## Meal deletion and Undo

Branch `feature/meal-deletion-and-undo` from `3b4f4376` after #218.
The [server checklist](../native_ai_server.md#meal-deletion-and-undo-after-ai5)
covers schema 63 and recovery.

- **Food → Edit → Delete meal** shows the original entry before a single
  confirmation. **Undo** restores the same ID and portions. The selected
  day's **Deleted meals** also offers Restore for the latest 100 deletions.
  Deleting consumption leaves saved templates and product labels alone.
  A saved slot can be logged again. Restore refuses to double-count it.
- In **Pete**, “Delete my last meal” uses today's latest entry by meal time.
  “Remove breakfast yesterday” or an exact meal label must match one
  entry. “Delete that” requires a recent matching conversation receipt.
  Check the displayed day, time, name and calories before tapping Delete
  meal. Only the latest turn has buttons, valid for three minutes. Use
  Food if the match is ambiguous or the action expires.
- Food checks the profile, locked row and expected revision and commits
  a new receipt with the change. On uncertainty use Check receipt or
  Check reply. No automated write retries. Neither model output nor the
  ChatGPT integration can trigger deletion.
- This is reversible removal from current consumption and recalculated
  reports. PostgreSQL retains the entry, event ID, timestamps and receipt
  history. Previous conversation replies, sent reports and private backups
  remain historical records. Clearing a conversation leaves meals alone.
