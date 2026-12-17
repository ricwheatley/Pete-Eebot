# Native Pete Eebot · decision and delivery record

Proposed AI1 decision, 17 December 2026. Baseline GitHub main
`8e58bdbf` includes the training changes through R4C and the phone delivery
fix. [R5](https://github.com/ricwheatley/Pete-Eebot/pull/206) remains independent.
[Operator runbook](native_ai_server.md) · [AI1](native_ai_handoffs/AI1.md) · [AI2 Food](native_ai_handoffs/AI2.md) · [AI2B Products](native_ai_handoffs/AI2B.md) · [AI2C Photo first](native_ai_handoffs/AI2C.md) · [AI3 Talk](native_ai_handoffs/AI3.md) · [AI4 Coaching](native_ai_handoffs/AI4.md) · [AI5 Mobile and usage](native_ai_handoffs/AI5.md)

## Decision

Keep one application and one voice, Pete Eebot. Introduce a provider port
in `domain/ai.py`, an internal application service and a fixed-endpoint
Responses adapter. Compose lazily. The model may interpret a meal, propose
one narrow read or draft prose. Only Pete resolves authority, performs
operations, verifies receipts and presents facts. No AI HTTP route or change
to a delivery job in AI1. Existing users need no credential or settings edit.

The boundary costs an extra adapter and a ledger migration. It lets us
replace the model independently, budget across workers and avoid exposing
MCP tokens, database access or prompts to the browser. Sending user data
outside Pete requires explicit enablement and minimisation. A valid schema
does not prove an estimate, an assertion of success or a coaching claim.

## Reuse and gaps on this branch

| Area | Existing path and boundary | Next change |
| --- | --- | --- |
| Mobile and console | FastAPI `api_routes/web.py`, console templates, existing manifest and iPhone icons. Browser session, role checks, CSRF, rate limits and standard view restrictions in web and dependencies. | Separate everyday Today, Food and Talk routes from maintenance. Reuse session lifetime, require CSRF on mutations and no-store on private responses. Test camera, library, safe areas, touch targets and installed navigation on device. |
| Ownership | `auth_users` and `auth_user_profiles` link accounts to active `user_profiles`. Current migrations and DAL use shared tables with explicit profile keys. A deployed schema layout cannot be established from this checkout. | Resolve the authorised assignment on each browser request. No inferred default, model-selected profile or reliance on search path. AI allowlisting is an extra check, never browser authorisation. |
| Nutrition | `NutritionService` and PostgresDal support profile reads, strict event replay, receipts, timezone, source, confidence, revision checks and amendments. Existing pairing and MCP confirmations remain separate. | Persist ingredient snapshots, template versions and request identities. Reconcile uncertain writes by stable event ID before any retry. Never confirm from provider prose. |
| Food quality | AI1 returns unverified ingredient estimates only. No evidence here of an authorised Tesco feed. | Prefer a profile catalogue keyed by barcode, brand, pack size and revision. Capture per-100 g or per-serving basis, label source and verification date. Reuse an exact verified match, retain consumed snapshots and recheck changed packs. Keep manual overrides separate from estimates. No autonomous searches. |
| Training and coaching | [Retirement boundary](training_programming_retirement.md), `coach_reports`, `coach_quality`, `api_services`, dated JEFIT routines and historical workouts. `get_coach_state` and `get_coach_report` are existing evidence contracts. | JEFIT owns the fixed four-week cycle, prescriptions and periodisation. Never prescribe a deload or assume one in week four. Missing or stale schedule stays unknown. Keep observations, calculations, decisions and interpretation visibly distinct. No replacement planner. |
| Voice and integration | `coach_voice` optionally uses local Ollama under `PETEEEBOT_LLM_*`. [Existing GPT instructions](pete-coach/01_Custom_GPT_Decision_Engine_Instructions.md) include channel-specific identity, goals and legacy examples. `integrations/chatgpt` enforces its own tool contract. | Leave Ollama and ChatGPT behaviour intact. Native instructions live in `application/pete_voice.py`. Exercise the same report fixtures in native and integration tests. Never copy an entire channel prompt or another person's goals into native context. |
| Operations | Profile command targets bind scheduled cron, Telegram recipients and jobs. Release checks, logs, metrics and health endpoints have independent scope. The signed GitHub deployment path invokes `resources/deploy.sh` with a locked install, preflight, dump, migration, verification, schedule and restart. | Keep availability independent of AI. Use private CLI summaries and correlation IDs first. Verify ledger restore and role grants before activation. Keep keys outside dumps and source. |

## Provider contract and limits

Checked the [official OpenAPI specification](https://github.com/openai/openai-openapi/blob/master/openapi.yaml)
and [official Python types](https://github.com/openai/openai-python/tree/main/src/openai/types/responses)
on 17 December 2026. Specification SHA-256
`47308c10091c7fb03ed842fffea3d08976fe1bcb9b1f3a5b396dadd0cc0c86ae`.
The guide pages were inaccessible here. Recheck [data controls](https://developers.openai.com/api/docs/guides/your-data)
and model-specific capabilities before enabling. No paid or live API tests.

- Stateless POST to `/v1/responses`, `store=false`, inline image data, strict
  `text.format` JSON Schema or one strict function. No web, file, code,
  provider history or parallel tools. Storage opt-out alone cannot guarantee
  zero retention. Review abuse monitoring, cache retention and project
  eligibility before transmitting sensitive data.
- Local JPEG, PNG or WebP up to 8 MiB and 16 MP. Re-encode a single frame
  with orientation corrected and metadata cleared, longest side 1536 pixels.
  HEIC conversion and request-body limits at the browser edge remain AI2 work.
- One retry for connection establishment timeout or explicit rate limiting
  with bounded backoff. No replay on ambiguous reads, server errors or
  quota exhaustion. Socket timeouts and elapsed checks between streamed
  blocks are best-effort, not a hard process deadline.
- Revision 58 records correlation ID, start time, profile, model, use case,
  pricing version, outcome, attempts, latency and token breakdown. The stored
  outcome describes the provider request. A subsequent local tool can still
  fail. No prompt, response, credential or image columns.
- A short PostgreSQL advisory lock serialises admission across profiles and
  workers. Reserve full configured input and output bounds in UTC day and
  month windows. Reconcile usage even on malformed output. Unknown costs
  stay held through the applicable window. Provider bills may differ because
  of incorrect bounds, price changes, credits, tiers or other project usage.
  Cache writes use a configurable surcharge. Reasoning tokens are already
  included in output. Keep a dated copy of each rate card separately.

## Delivery order

1. **AI1** · foundation. Configuration, service, protected probes, image
   sanitisation, read-only daily totals, ledger and usage reporting.
2. **AI2** · [Food diary](native_ai_handoffs/AI2.md). Start with manual saved breakfast/lunch, extensible slots,
   one-tap immutable logs and receipt reconciliation without AI. Follow with
   opt-in photo/text estimates, history and revision-safe corrections.
   [AI2B](native_ai_handoffs/AI2B.md) adds checked labels and per-ingredient
   calculations. The user selects the exact product. Model output cannot
   create, verify or implicitly link a label.
   [AI2C](native_ai_handoffs/AI2C.md) makes speed the priority before Talk.
   A photo alone should log a recognisable meal with a rough estimate.
   Exact products, typing and portion corrections are optional.
3. **AI3** · [Talk](native_ai_handoffs/AI3.md). Add persistent profile threads, bounded recent context,
   selective retrieval, deletion and typed reads/writes. Require explicit
   user intent for writes. Never display a model assertion as a receipt.
4. **AI4** · [Coaching](native_ai_handoffs/AI4.md). Reuse deterministic state and reports, dated goals,
   recent workouts, historical comparisons and freshness. Keep user-managed
   preferences separate from inferred summaries. Test unsupported claims.
5. **AI5** · [Mobile and operations](native_ai_handoffs/AI5.md). Add Home
   Screen shortcuts, offline feedback, private usage and owner budget views.
   Exercise recovery on synthetic data. Device, provider and private restore
   acceptance remain separate release checks. Continue supporting ChatGPT.
