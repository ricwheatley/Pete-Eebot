# AI2B · Checked products and ingredient corrections

Base `edcf7a57` on GitHub main, after #209. Branch
`feature/food-product-catalogue`. R5 remains independent.

- `7f3a2ce` adds revision 60, label receipts, deterministic portion
  calculations and versioned snapshots within the existing Food transaction.
- `3f54bc5` adds **Food → My products**, per-ingredient corrections,
  preview and mobile controls. See the [release steps](../native_ai_server.md#ai2b-checked-products).

## Decision

The profile catalogue is the reusable local source for Tesco and other
regular purchases. An authenticated operator checks the pack or a dated
retailer/manufacturer reference and selects **Save checked label**. Pete
records the operator, date, basis, pack, optional serving and barcode.
This is a user attestation. A valid check digit alone proves nothing about
the food. No seed products, retailer API, remote fetches or automatic
matches from free text or photos. References are inert text.

The browser loads the current profile's latest labels on demand and
filters by brand, name, pack or barcode in memory. The server serialises
label changes with other short Food writes for the same profile. Existing
barcodes compare as padded GTINs. An edit appends a revision. Selecting
**Change product** explicitly adopts a new version. Older saved meals
and logged entries keep the original label, even for portion corrections.
An uncertain save uses the same read-only receipt recovery as a meal.

Pete scales from the original portion and sums before rounding. Only use
compatible units. A serving without a size can be counted when nutrition
is per serving. No inferred mass-to-volume conversion. Missing optional
nutrients remain unknown in the calculation. The existing nutrition
service still enforces per-meal limits and requires a positive macro.

For a mixed meal, enter nutrition for each unlinked ingredient. These
values remain estimates. Matching original native photo or text receipts
can supply gram-based estimates from stored macros without another model
request. A whole-meal override preserves the calculated breakdown. Old
manual or whole-meal-only suggestions stay manual until each portion has
a basis. Corrections preserve log identity and check the current revision.
An external edit invalidates the old portion display.

## Phone check

1. On a disposable profile add a checked product with a serving size. Find
   it by barcode and use two servings in a saved breakfast.
2. Revise the label. Log the saved breakfast once. Check **Portions** for
   the original revision. Halve the meal and compare the diary totals.
3. Edit the entry and use **Change product** to select the new revision.
   Add an estimated ingredient. Check the breakdown and an explicit manual
   override. Confirm the other profile cannot see the product.

## Evidence and next work

Local unit/contract, installed package and disposable PostgreSQL tests
cover profiles, revision 59 upgrade with receipts, retries, concurrent
writes, stale edits, CSRF, role restrictions, mixed sources and copying a
database with both label versions. A local headless Chromium harness
exercised 320–1280 px widths, label search, edits, linked portions,
removing the last product, overrides, uncertain writes and mocked AI
regressions. See PR checks for repeatable CI. Physical iPhone, live
provider and production backup recovery remain unverified.

### Suggested next prompt

Start AI3 Talk on a dedicated branch from the latest GitHub
main after AI2B merges. Read the native AI decision and handoffs. Reuse
FoodService, require explicit action intent and exact label selection,
and preserve revision checks, profile boundaries, MCP confirmations and
JEFIT authority. Add bounded persistent history and deletion controls.
Keep R5 independent. Use synthetic data and mocked providers only. No
paid calls, merge or deployment.
