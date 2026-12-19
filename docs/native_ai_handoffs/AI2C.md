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
  per side, and originally sent a JPEG up to 3 MiB. The existing server image
  checks, budget and profile policy still apply. Pete keeps no photo.
  Phone library storage and provider handling are separate concerns.

## Optional photo hints after #228

Branch `feature/food-photo-hint` from `4e565183`. Enter an optional food
name before taking or choosing a photo in Food. In Talk, use **+ Hint**
before **Log photo** or **Estimate only**. Both send the hint and image in
one nutrition request. A blank hint preserves the immediate photo flow.
The hint can clarify a lookalike dish. Pete still estimates portions and
requires a verified receipt before reporting a write.

The hint stays separate from Describe and chat drafts. Cancelling the picker
keeps it available. Sending consumes it. Talk includes the hint in the
request hash only when supplied and keeps the original photo action in
history. Pete saves no separate caption or image. The resulting food names
and assumptions can reflect the hint. No schema or configuration changes.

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

## Post-AI5 photo reliability

Branch `feature/photo-upload-recovery` starts at `d6e4f317`. Two uploads
returned HTTP 400 with zero response bytes followed by 404 on receipt
lookup. The first had no corresponding new AI ledger entry. A local
empty-response simulation reproduced the missing explanation. The origin
of the interrupted live requests remains unconfirmed.

- `91825c6` adds a strict upload check action on the existing authenticated
  route. It validates the current profile scope and returns the matching
  test ID and byte count. It bypasses estimation and diary operations.
- `cdf075c` reduces larger images in steps to fit a 160 KiB JPEG before
  transmission. The same helper serves Food and Talk. Compression can
  lose fine detail. Food retains the observed transfer failure while
  checking the receipt. No automatic write replay or new image storage.
- No migration, credentials, provider, proxy or service change. After
  review, follow the [connection check](../native_ai_server.md#test-the-photo-connection-without-spending-credits)
  before testing an actual photo. Live iPhone acceptance remains open.

### Original suggested next prompt

Review photo-first Food acceptance before AI3. Preserve camera-first rough
estimation and optional corrections. Start Talk on a dedicated branch from
latest merged GitHub main, with bounded profile history, deletion, typed
reads and explicit revision-safe actions. Keep R5 independent, maintain
JEFIT authority and MCP confirmation rules, use mocked providers, and
leave paid calls, merges and production changes for separate approval.
