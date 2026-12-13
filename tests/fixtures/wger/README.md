# W01 synthetic provider contracts

These are authored examples, not recordings of an athlete or live Wger account.
`v2_2_5_outcomes.json` uses the response fields in `docs/wger_openapi.yaml`
(API v2, info.version 2.5.0), including numeric log/session IDs. Unit IDs agree
with upstream tag 2.5 constants; tests also remap IDs to reject accidental reliance
on those constants. Missing optional response fields are intentional.

`v2_2_5_identity.json` contains partial catalog/translation objects and a routine
page: distinct base/translation IDs, duplicate display names, and a public
routine before another name/date match. These are lookup scenarios, not claims
that the shown exercise IDs identify real exercises or accounts.

`v2_2_5_export.json` pairs local payloads with expected wire entries/configs.
It deliberately records current mismatches: an unachievable barbell load passes
through, a duration hint still emits repetitions, and a per-side hint still
creates one entry. These tests characterize limitations, not desired W04 behaviour.
No provider acceptance, computed routine schedule, rounding, or UI is simulated.

See `docs/wger_payload_outcome_contracts.md` for pinned upstream sources,
provenance, ownership implications and verification limits. Tests are offline;
they must never refresh fixtures using configured credentials.
