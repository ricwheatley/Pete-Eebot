# AI2C · Photo-first Food

Branch `feature/photo-first-food` starts at GitHub main `8430e405` after
#210. R5 stays independent. AI3 has not started.

## Everyday decision

Speed takes priority over precision. On an enabled profile, **Take photo**
comes first on today's Food screen. Choosing the image submits it once.
No typing, catalogue setup or in-app approval is required. Choose photo
and one-tap saved meals remain available. Describe and manual entry are
fallbacks. Keep this priority when adding Talk.

- `742afc6` accepts an image without a description. The provider should
  estimate ordinary portion uncertainty, explain material assumptions
  briefly and avoid claiming verified labels. Low confidence or absent
  food still prevents a write. Invite a clearer shot.
- `fbf52db` prioritises the camera, separates unfinished text from photo
  submissions and displays preparation, estimation and recovery states.
  Show acceptance only from a matching committed receipt. If a photo
  write or correction has an uncertain result, do one read by event ID.
  Never repeat the upload or write automatically. An inconclusive check
  leaves **Check receipt** available. Only the pending UUID goes into
  session storage.
- The browser decodes an image up to 16 MiB, draws at most 1536 pixels
  per side, and sends a JPEG up to 3 MiB. The existing server image
  checks, budget and profile policy still apply. Pete keeps no photo.
  Phone library storage and provider handling are separate concerns.

## Correcting a photo

Choose ½, ¾, 1, 1½ or 2 in the accepted receipt or diary. These are
absolute portions of the original estimate. Each selection is an immediate
amendment of the same log. **1** restores the original totals. The server
uses profile-scoped native snapshots and the current revision. The browser
supplies no macros. The existing receipt transaction stores the original
revision and percentage with the amendment. No AI request, new table or
change to the ChatGPT confirmation contract. A full edit or external
amendment ends quick adjustment access to the old photo basis.

## Evidence and continuation

The guarded PostgreSQL suite includes `tests/integration/test_photo_food.py`.
It covers photo-only submissions, unclear images, disabled profiles,
historical dates, isolation, stale edits, restored amounts and replay.
Local headless Chromium tests with synthetic inputs covered 320–1280 px
layouts, photo capture and library selection, unreadable images, a
mismatched receipt, lost responses after commit, receipt recovery and
corrections. The browser harness was local. It does not prove iOS camera
or HEIC behaviour, live quality, cost or latency. Follow the
[operator checks](../native_ai_server.md#ai2c-photo-acceptance) after
separate approval and provisioning.

### Suggested next prompt

Review photo-first Food acceptance before AI3. Preserve camera-first rough
estimation and optional corrections. Start Talk on a dedicated branch from
latest merged GitHub main, with bounded profile history, deletion, typed
reads and explicit revision-safe actions. Keep R5 independent, maintain
JEFIT authority and MCP confirmation rules, use mocked providers, and
leave paid calls, merges and production changes for separate approval.
