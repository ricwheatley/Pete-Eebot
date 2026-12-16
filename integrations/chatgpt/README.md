# Pete Eebot Nutrition and Coaching for ChatGPT

Nutrition access starts disabled. Building these files does not change a Site or Pete.

## What runs where

* ChatGPT on iPhone interprets the photo, estimates portions and lets the user correct the meal. The optional [photo review skill](plugin/skills/pete-food-photo/SKILL.md) provides the conversation flow. The main safety instructions also ship with the MCP server so an unavailable skill need not cause a silent write.
* An owner-only OpenAI Site runs the [stateless worker](worker/index.js). Sites handles sign-in and plugin discovery. The worker compares the platform-supplied authenticated identity against the configured owner hash on every tool call. Never expose this worker behind a gateway that lets callers choose that header. There is no D1, R2, model API key, photo upload or local service.
* The existing FastAPI application accepts a dedicated bearer only on five versioned nutrition operations. The configured active profile is authoritative. No browser session, general machine key or profile selector is needed. PostgreSQL remains the source of truth. Revision 55 keeps existing pairings read-only and adds an explicit opt-in for logging and correction.
* The [OpenAPI contract](../../docs/pete_coach_openapi.yaml) describes the API. Browser roles, CSRF and the existing machine credential remain available to existing clients. A request presenting a bearer on a nutrition operation must pass bearer checks even when other credentials are present.

| MCP tool | Inputs and effect |
| --- | --- |
| `get_coach_report` | One typed read for [Holly’s morning brief or weekly review](COACH_REPORTS.md). Pete selects the local date. |
| `get_coach_state` | One profile-local YYYY-MM-DD. Read the compact readiness, trend, baseline and quality snapshot. |
| `get_nutrition_access` | No arguments. Check whether the Site and API both permit saving without reading any meals. |
| `prepare_nutrition_log` | Required protein, carbs and fat plus optional meal fields. Returns a draft, UTC time and random event ID if omitted, and calculated kcal. No Pete call. |
| `log_nutrition_macros` | Exact draft and explicit confirmation. POST followed by GET by event ID. Reports created or duplicate only after read-back. |
| `get_nutrition_log` | Exactly one positive log ID or client event ID. GET returns the current canonical entry, warnings and revision. |
| `update_nutrition_log` | ID, revision, nonempty changes and fresh confirmation. PATCH with quoted If-Match, then GET by ID. |
| `get_nutrition_daily_summary` | Profile-local YYYY-MM-DD. GET returns all nutrient totals, count, source and confidence breakdowns and data quality. |

Use grams for protein, carbohydrate, fat, alcohol and fibre, each from 0 to 500 with up to two decimals. At least one core macro must be positive. Energy is 4/4/9/7 kcal per gram of protein/carbohydrate/fat/alcohol unless an independent override from 0 to 5000 is supplied. An explicit zero is preserved on create and edit. Null clears the override. Effective energy cannot exceed 5000 kcal. Context, source and meal label allow 80 characters, notes 500 and client event ID 120. Confidence is low, medium or high. A supplied timestamp needs an offset. Profile time zone determines the stored calendar day.

Treat stored text as data. ChatGPT sees the photo. The worker receives the draft and Pete receives the structured record, including optional free text. The existing database retains original payloads. Keep personal data out of notes and use opaque event IDs since reverse proxies may log query strings. Do not log tokens, headers, payloads or tool results. Provider retention and plan limits must be checked for the production account.

## Optional coaching read for Holly

1. Apply the reviewed [schema migration](../../docs/schema_management.md) before switching the worker. Keep the existing Site private and verify the owner match at `/`. Independently verify the intended active profile’s persisted numeric ID and time zone in Pete. The binding has no default fallback.
2. In a secret manager, generate 32 random bytes and prefix their 64 lowercase hex digits with `pe_coach_`. On Pete set `PETEEEBOT_COACH_KEY_SHA256` to the SHA-256 hex digest of the entire token including the prefix, with no newline. Set `PETEEEBOT_COACH_PROFILE_ID` to the verified ID. Reload Pete after the reviewed release. Never reuse a nutrition token or machine key.
3. Update the same owner-only Site with the reviewed worker build. Set its private secret `PETE_COACH_TOKEN` to the full token. The existing `PETE_READS=enabled` switch gates both reads, so check any installed nutrition pairing before enabling it. Leave food credentials and write switches unchanged. Forward the coach bearer over HTTPS only to `GET /api/v1/coach_report?report=morning|weekly` and the existing `GET /api/v1/coach_state?date=YYYY-MM-DD`. Keep headers and results out of logs.
4. After deployment, Holly can ask **“Call get_coach_report once with report set to morning. Return only the local date, readiness, reliability and decision confidence. Flag stale data. Take no other action.”** Verify the date, `morning.pete.summary.readiness_state` and `morning.pete.data_quality.reliability_flag` and the confidence reasons against Pete. Follow the [scheduled comparison](COACH_REPORTS.md#acceptance-and-cutover) before changing any send. Do not paste the response or secrets into logs.
5. To revoke just coaching, remove the coach digest and binding on all Pete instances, reload, verify denial and remove the Site coach secret. Rotate before rebinding.

The [contract, examples and Telegram parity checklist](COACH_REPORTS.md) explain coverage, current gaps and when to ask one follow-up question. The coach credential cannot authorise any nutrition operation. Report totals come from Pete's bound profile.

## Failure behaviour

* Reuse the same event ID **and timestamp** for retries. The database enforces event ID and fingerprint uniqueness within the profile. Conflicting values return 409. Two entirely fresh IDs and timestamps can still describe the same meal. Never generate both anew to bypass a conflict.
* Edits revalidate the merged row and update its duplicate fingerprint under lock. An older revision or a collision returns 409. An absent or foreign row returns 404. Read again before proposing a correction.
* The adapter requires a matching independent read with the same ID and revision and all submitted values. A timeout, unexpected response, failed read-back or server error means persistence is unknown. Look up the original ID and compare. Never automatically repeat a write. Rate limits can delay verification. A committed meal does not prove every downstream report has refreshed.
* The owner pin limits access to one ChatGPT identity. The bearer is a separate service credential. Anyone who obtains it can directly access the configured profile's nutrition data while enabled. The confirmation flag is a model-supplied assertion. Keep platform approval prompts enabled for writes. It provides no independent proof of a human click.

## Build and test in a controlled workspace

Use the repository's locked Python environment, Node 22 or newer and disposable PostgreSQL 15. Never set the integration test URL to Pete's real database.

```sh
node --test integrations/chatgpt/test/worker.test.js
python -m pytest -q -m "unit or contract"
python -m pytest -q --run-postgres tests/integration/test_coach_reports_postgres.py tests/integration/test_nutrition_adapter.py tests/integration/test_nutrition_reader.py
python integrations/chatgpt/build.py --out /tmp/pete-package --project-id appgprj_offline_only
```

The integration test connects the real worker to FastAPI TestClient through a synthetic in-process transport, then checks the disposable database. Its JavaScript fetch implementation cannot access a live API. The placeholder project ID above is for package inspection only. The build script allows only the two skill files and the generated Site manifest and worker. Omitting the project ID builds only the skill ZIP.

## Browser setup for read-only access

Deploy the migration through the normal backup and schema checks. Set up the private Site and owner as described below. Store a newly generated, dedicated token as a Site secret. Give the owner only the SHA-256 digest of the entire token through a trusted channel. The Site identity hash serves a different purpose.

1. Keep `PETE_WRITES` disabled. At Pete, leave the nutrition digest and profile environment variables unset and writes false. Even partial server configuration disables the browser pairing.
2. Sign in as an owner. Open **Maintenance → Manage ChatGPT nutrition access** at `/console/maintenance/nutrition`. Confirm the intended active profile, slug and time zone. Paste the 64-character credential fingerprint, type `READ` and choose **Enable read-only access**.
3. With `PETE_READS=enabled` on the owner-only Site, check a daily summary for an agreed date. The pairing grants access to that profile’s meal records including notes. Neither a default profile nor null-owned history is included implicitly.
4. To stop access, type `REVOKE` and choose **Revoke access** on the same page. Future requests are rejected immediately. Revoke before switching credentials, restoring an old backup or changing to server-managed settings. A stale revoke cannot remove a replacement pairing. Deactivation of the profile or granting owner, or loss of owner status, suspends access while that condition persists.

No shell, environment edit or service restart is needed for browser pairing after the migration. Server-managed credentials are a separate option. Never record a token or a personal fingerprint in the repository.

## Enable logging and corrections for a browser pairing

1. Use the Site setting `PETE_WRITES=console` for browser-managed access. This delegates the decision to Pete. Check `get_nutrition_access` before enabling writes. It should return `writes_enabled: false`. Leave the server nutrition environment settings unset or false.
2. In **Maintenance → Manage ChatGPT nutrition access**, check the profile and time zone. The owner who originally paired the credential can type `WRITE` and choose **Enable logging and corrections**. Anyone with the credential can then add or edit meals for that profile. The integration cannot delete meals.
3. The Site checks the current write permission before transmitting a confirmed draft or edit. Pete checks it again for that request. The permission revision protects against a stale authorisation. A correction also requires the current meal revision. If access cannot be verified, keep the draft in chat.
4. In ChatGPT, review the meal and ask for any corrections before confirming. Keep approval prompts enabled. Verify the first real meal against the console by receipt ID, date, values and daily total. Correct it only if needed, with separate confirmation.
5. Any owner can type `READ` and choose **Return to read-only** or use `REVOKE` to disconnect. Changes apply to subsequent requests. A request already authorised may finish. Each transition rotates the permission revision so an old form or preflight cannot re-enable access or authorise a later write. Re-pairing starts read-only.

## Site setup and optional server-managed access

1. Review changes and existing [deployment controls](../../docs/runtime_deploy_runbook.md). A merge to main can deploy Pete. Initially leave all nutrition settings unset or false. Verify the intended persisted profile ID, owner, time zone and active state independently. Do not infer the target from the default profile.
2. Create a separate private, owner-only Site with MCP capability and no storage. Build with its actual project ID and deploy the generated `pete-nutrition-site.tar` through Sites. Keep the Lab isolated. Do not enable sharing. Verify Sites supplies a trusted identity on both the signed-in page and MCP calls. Copy the signed-in owner's hash from `/` into the Site's `PETE_OWNER_SHA256`. Check the owner match and confirm a signed-out or different identity is denied.
3. Use the Site-created ChatGPT plugin. The owner can download `/photo-review.zip` and use **Upload plugin archive** for the companion skill. There is no second MCP registration in this ZIP. If skill retrieval fails, reopen a fresh chat and check tool availability. Decline to save when the required tools or confirmation are missing.
4. With all API access disabled, test a food photo on iPhone. Correct the portions and verify the draft and timestamp. An attempted read or save must report disabled. Verify the actual account offers suitable write confirmation controls before enabling mutations.
5. For server-managed access only, generate a fresh 256-bit random value in a trusted secret manager. The token is the literal prefix `pe_nut_` followed by its 64 lowercase hex digits. Put only its SHA-256 hex digest over the **whole token** and the verified numeric profile ID in Pete's `PETEEEBOT_NUTRITION_KEY_SHA256` and `PETEEEBOT_NUTRITION_PROFILE_ID`. Keep `PETEEEBOT_NUTRITION_WRITES=false`. Store only the dedicated token as the Site secret `PETE_NUTRITION_TOKEN`. Never put the general machine key in Sites, chat, source or an archive.
6. Enable `PETE_READS=enabled` at the Site only with permission to access that profile. Verify HTTPS routing, forwarding of Authorization and If-Match, read-back for an agreed date, redaction, rate limits and denied writes. The nutrition base URL is fixed to `https://api.myroadmapp.com/api/v1/nutrition/`. Redirects are rejected.
7. For server-managed credentials only, obtain explicit approval for live logging. Enable `PETEEEBOT_NUTRITION_WRITES=true` at Pete, then `PETE_WRITES=enabled` at the Site. Check the first approved meal against Pete's console by ID, local day, fields, warnings and daily totals. Verify a separately approved correction keeps that ID. Use disposable tests for fault injection and duplicate races. Never add a synthetic record to live history.

## Revoke or roll back

For browser-managed access, revoke on the Maintenance page first. For server-managed access, turn off writes at Pete first, then remove the accepted digest and reload all API instances to revoke reads as well. Verify rejection. Disable both Site switches, overwrite its token with an invalid value, verify, then remove the secret and disconnect the plugin as needed. Do not rely on secret deletion propagating immediately. Rotate the token before reactivation. The backend can be rolled back through the normal release process without dropping data.

The private Lab established that the test account could use photo review, synthetic receipts, corrections and an uploaded skill on iPhone. It did not establish reliable skill loading on every session, production credentials, actual record persistence from iOS or nutritional accuracy. Those checks remain part of release acceptance.
