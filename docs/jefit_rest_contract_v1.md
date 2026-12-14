# JEFIT completed workout reads · offline contract v1

2026-12-13 · [J01](jefit_delivery_plan.md#j01--characterize-completed-workout-reads)
· [Guide](jefit-mcp.md) Git blob `87d593412bf62ef8ba473079e990bf50f1b03092`
· [Fixtures](../tests/fixtures/jefit/) · [Executable examples](../tests/infrastructure/test_jefit_rest_contract.py)

**No completed session can be admitted on current evidence.** JEFIT controls
strength training. Pete may eventually record finished observations. This
contract authorizes no request, persistence, source switch or prescription.
Revisit the version and tests when raw REST evidence changes. MCP descriptions,
transformed data and successful writes cannot validate a read contract.

## Evidence and decisions

The original J01 matrix below records the guide and synthetic baseline.
[J06V](#j06v-extension-v11) supersedes earlier claims of no provider observations
and the hypothetical query and pagination requirements for new captures. Section numbers cite
the supplied beta guide. Tests exercise authored JSON and local policy only.
Even the envelope, counts, IDs, timestamps and parent convention in the fixtures
are hypotheses. Each no-go stays closed until direct evidence or an explicitly
approved conservative policy covers that assumption. Production still requires
verified identity, completion, window coverage and every enabled metric's units.

| Boundary | Guide | Synthetic result (test name fragment) | Unknown and gate |
| --- | --- | --- | --- |
| Access | §§1–2,11 bearer identifies account, example has user_id | empty_truncated rejects missing or mixed owners | Stability, presence and independent ownership proof unknown. J02 may build inactive bindings only until verified |
| Range | §§7,9 two different filter families | distinct_filter, source_day separate exclusive seconds and 23/25-hour local days | Session encoding, edges, zone, DST and selection clock unknown. No J04 checkpoints |
| Shape | §§6,11 most reads wrap data, nested logs and log_sets shown | malformed, incomplete, empty_truncated distinguish structural failures and empty observations | Envelope, defaults, page termination, caps and count meaning unknown. No complete or zero-activity claim |
| Finish | §§7,9,11 session can precede logs, no finish flag shown | no_completion excludes ambiguous, active and changed revisions | No verified finality rule. No completed history or J05 consumption |
| Keys | §§10–11 global/local session and local children | parent_conflict, missing_session, scoped_keys reject mismatches or separate collisions | Set parent namespace and replacement stability unknown. J03 may retain scoped versions without automatic merging |
| Exercise | §§3,10 list global vs detail local | custom_detail resolves only a unique catalog match | Catalog freshness and coverage unknown. No inferred joins |
| Metrics | §§4,11–12 five kinds, pounds and rest seconds | mixed_session, unsupported_and_missing preserve types, zero and omissions | Local conversion allowed for tests. No live metrics or aggregate interpretation |
| Revisions | §12 replacement can drop logs, deletion hides logs, cached 200 possible | correction_move, deleted_custom retain prior evidence even when counts agree | No reliable ordering, tombstone or cache horizon. No deletion by absence |
| Failures | §2 status, body and account limits | failure_is_unavailable, account_backoff bound retries | Read quota, header availability and deployed error shapes unknown. No fallback |

## Smallest read surface

Only direct HTTPS GET on the exact origin and path below, with **both** bounds.
Use a protected, explicitly read-only personal access token as bearer. Elite is
checked on every request. Reject redirects, alternate hosts, userinfo, non-GET
methods and scope uncertainty (null scope can grant full access). Never put
secrets into URLs, commands, exceptions or logs.

```text
GET https://www.jefit.com/api/v2/user/sessions?startDate=…&endDate=…
```

Expect sessions → logs → log_sets. Start without select/expand. A misspelled
path can silently omit a collection. Never repair this by assuming an empty list.
No routine, plan, social, write or exercise-history request is needed.
`/api/v2/user/exercises/{global_id}/logs` uses **exclusive** Unix seconds
`start_date` and `end_date`. Omitting the lower bound can return all history.
Do not transfer that syntax to sessions or infer it from integer example dates.

Optional diagnostics under separate scope, same origin and GET only:

* `/api/v2/user/sessions/{local_id}` for one known session to compare missing
  children. `/api/v2/logs/{log_id}` for one known log to check parent and ID
  forms (§10 suggests integer local ID, verify before relying on routing).
  Neither establishes complete list coverage. Never guess IDs.
* Only if a custom join is needed, §10 suggests
  `/api/v2/exercises?select=id,local_id,name&limit=2000`. Minimize to IDs
  where supported. §5 describes a library list and separate user exercises.
  Verify inclusion of owned rows, offset/end semantics and freshness before
  trusting a mapping. A fixed limit proves nothing about completeness.
  Leave unresolved if this broader read is outside scope.

Freeze source IANA zone and retained command calendar. Internally represent
inclusive dates by [first local midnight, midnight after last date), converted
independently to instants. Reject reversed or unbounded ranges. Verify ambiguous
or nonexistent boundaries, overnight sessions, session vs child dates, edit
clock and out-of-window returns before assigning days. Never assume 86,400
seconds per day. Proposed seven/30-day overlaps cannot prove coverage or find
arbitrary old edits. No automatic widening.

Validate status, media type, bounded size and complete JSON before inspecting
each page. Empty body, missing/null/wrong-shaped arrays, stubs, invalid rows,
unresolved parents, unexpected metadata, partial pages and count discrepancies
block publication. Treat empty logs or sets as incomplete. A valid empty data
array is an empty observation only. Even matching exercise_count may hide loss.
No documented session pagination or truncation guarantee. Do not borrow routine
counts or benchmark has_more. Require verified end conditions, same-origin
bounded continuation, cycle/count/duplicate checks and consistent snapshots.
If unverifiable, retain partial or unavailable coverage. Never advance a
watermark, renew freshness or replace history from such reads.

## Authority, identity and completion

Follow [connections](provider_connection_contracts.md) and
[commands](profile_command_contracts.md). Preserve one lifetime owner per
account and one binding per provider/profile. Pin persisted profile, connection,
provider origin, verified account, source zone and target. Check original actor,
assignment, active profile, enabled binding and credential envelope under lease
through fetch and reconciliation, including retries and rotations. No default,
global credential or other profile fallback. Require independent owner
corroboration and one matching user_id on every session across all pages.
A token, display name, first row or empty result alone cannot establish identity.
Stop on conflict. Do not retain foreign data.

Within that scope keep resource kinds separate. Preserve session id and integer
local_id as a pair. Compare log session_id and local_session_id to both.
Scope log local_id by session and set local_id by log. Preserve exercise_log_id
verbatim. Its equality to log local_id in the fixture is provisional. Keep
date, edit_time, original order, set index and type. Index supports presentation,
never identity. Reordering, ties, changed parent, reused IDs, or changed global
to local pairing cannot prove continuity. Preserve full opaque d_ and u_ strings
including zeros. Resolve a detail-local custom ID only via a unique authoritative
same-account catalog pair consistent with the list and parent. No padding,
prefix removal, numeric coercion, display-name matching or Wger equivalence.

A finished session requires a verified provider final state or a verified
finished-only endpoint invariant that distinguishes active, paused, abandoned
and draft sessions. Bind that proof to this owner, exact session and revision.
Require validated shape, coverage, freshness and coherent children before
publication. The test's independent proof is hypothetical. No field in these
fixtures supplies it. Even an apparent completed flag, elapsed time, routine,
nonempty logs, old date or repeat read cannot substitute. Withhold ambiguous
observations separately and re-evaluate after edits. Never infer Pete plan
completion, side, calibration, maxima or adjustments.

## Logged sets and units

Use log record_type and §11 logged fields. §4's abbreviated “only” and
day-exercise applicable_set_fields or defaults do not define logged metrics.
Every set has local_id, exercise_log_id, index, type and date. Preserve default,
warm-up, drop and failure separately. Unknown types stay unsupported.

| record_type | Candidate fields | Limits |
| --- | --- | --- |
| weight_and_reps | weight, reps, interval | Keep pounds even with metric display. Decimal pounds × 0.45359237 gives kg without early rounding |
| reps | reps, interval | No assumed external load |
| duration | duration | Keep raw, no kg × reps |
| reps_and_duration | reps, duration | Preserve both without inferring pace or load |
| cardio | duration, calories, distance, speed, laps | Keep separate, no conversion or inferred totals |

Interval is rest in seconds. Null means unrecorded. Preserve absent, null and
measured zero distinctly. Planned weight_lbs, log record and session total_weight
cannot fill missing weight. Duration scale, distance, speed, calorie conventions,
aggregate time/load units and inclusion rules remain open. Preserve original
values and unit_system at each level. Never double unilateral work. Flag missing
core fields, conflicting units, malformed numbers, unsupported fields or kinds
as omissions. Keep valid siblings distinguishable without claiming a complete
aggregate. No automatic cross-source summing with Apple or Dropbox.

## Failure and revision policy

* 400 single error, errors array or empty body requires request review.
  401 invalid_token stops for same-account reauthorization. On 403 distinguish
  entitlement_required (Elite lapse), insufficient_scope (stop, never escalate)
  and forbidden_resource (ownership review). Unknown failures stop too.
* Coordinate account-wide reads. On 429 wait at least Retry-After seconds.
  Stop if absent, invalid or outside the time budget. Allow at most one extra
  GET shared across throttling and 5xx, rechecking authority. No write retries.
  Timeout, redirect, malformed success, 404 or exhausted budget leaves coverage
  unavailable. Keep sanitized reason codes only.
* Append immutable observations with source, bounds, observed time, raw facts,
  omissions and provenance under restricted access. Exact retained target,
  source and window replay returns its receipt without refetch or republication.
  Changed inputs conflict. Deduplicate identical rows within one observation.
  Quarantine conflicting duplicates. A new authorized observation can supersede
  only after identity and ordering checks, atomically with coverage. edit_time
  resolution, monotonicity and propagation to children are unverified.
* Preserve both revisions on corrections. Invalidate old and new day coverage
  on possible moves until reconciled. A shorter replacement, disappeared session,
  hidden custom log, stale 200 or reappearance is inconclusive. Require positive
  verified deletion evidence before changing current deletion state. Retain
  history even then. No such signal is established.

## Pete boundaries

`pete_e/domain/daily_sync.py` currently refreshes after successful Withings,
Apple and Wger steps and uses eight Wger dates. Keep other sources independent.
`infrastructure/wger_workout_ingestor.py` under `pete_e` leases the source,
reuses target-derived imports, normalizes units and reconstructs set numbers.
`infrastructure/wger_evidence_repository.py` can replace current pointers for
an entire successful window. Reuse its transaction, retry and failure isolation
principles. JEFIT has nested sets and silent omissions, so window replacement
is unsafe. See [Wger evidence](wger_evidence_contracts.md) and the daily sync,
workout ingestor and integration evidence suites. Preserve the immutable
attested Wger slot even after disconnect, uncertain-create journal, UUID gates,
quarantine, explicit reports and both loaded generator gates. No additional
execution, historical attribution, bootstrap or repair. J06 activation and
J07 retirement remain separately gated by the plan.

## Separately authorized read-only verification only

1. Obtain explicit operator consent for one known account, a fixed source zone,
   exact dates, evidence handling and a request cap. Confirm Elite, read-only
   scope and independent owner reference privately. Require current documented
   safe bound encoding before sending anything. Disable redirects, tracing,
   body capture, proxy logging and automatic retries.
2. Limit to two adjacent preselected local dates and three list GETs maximum
   (each date and their union). Start with the smallest known populated date.
   Inspect raw HTTP in memory. Compare owner, envelope, child keys, boundary
   membership, counts, units and terminal metadata with independently known
   observations. Stop on any access error, throttle, unexpected owner, shape,
   pagination, out-of-range data, ambiguity or budget exhaustion.
3. Compare existing known finished and unfinished examples only if already
   present. Do not create, edit, delete or induce failures. Absent controls,
   DST, high-volume limits, replacement and cache behavior remain unknown.
   Further dates, repeat probes or optional detail/catalog reads need separate
   authorization. A small sample cannot certify universal completeness.
4. Discard payloads. Record only reviewed, non-identifying field/type findings,
   status classes and pass/unknown decisions. No headers, tokens, IDs, dates,
   names, private values, screenshots or raw logs in records or fixtures.
   Stop and follow incident handling on exposure. Review gates before any use.

## J02 offline identity boundary

[J02](jefit_handoffs/J02.md) exercises a single prepared sessions GET with
synthetic ISO date bounds. The injected attestation for the exact PAT and
the injected single-response transport are test dependencies. No such
attestation API, encoding or proof has been verified on JEFIT. Require HTTP
200, JSON up to 1 MiB, an unambiguous data-only envelope, nonempty rows,
positive integer ID pairs and matching integer owners. Discard the body.
This checks identity only. It confers no completeness, metric, checkpoint
or completion authority. The size check applies to the supplied offline body.
Any future live transport must bound the stream before buffering and meet
all verification and retry limits above.

## J03 offline evidence boundary

[Storage](jefit_evidence_contracts.md) retains synthetic projected observations
and local audit pointers only. Every completion, coverage, ownership and unit
verification requirement above still applies. No direct observations added.

## J04 synthetic page protocol

No new provider evidence. [Offline reader](../pete_e/infrastructure/jefit_reader.py)
uses J02's fixed GET builder and independent read-only proof on every attempt.
Only an injected test double receives prepared requests. The harness adds
one-based page numbers to ISO date bounds and requires exactly data, page,
pages, total and snapshot. These fields and the seconds clock are hypotheses.
Limit each JSON page to 1 MiB and a window to 16 pages. Check sequence,
stable snapshot and counts, unique IDs, exact owners, J03 tree validation
and all session and child dates against the same half-open instant interval.
Reject an incomplete window as a unit. Never follow supplied links. Nonzero
Age flags possible cache lag. Even structurally valid pages lack coverage,
freshness and finish proofs.

Use one shared AccountBudget across all synthetic imports in the process.
Supply an explicit rolling minute cap per account. Pages and retries consume
it under the source lease. Allow one extra request across the entire read,
shared between 429 and 5xx. Sleep the full valid Retry-After delta up to 60
seconds and check the monotonic deadline before another attempt. Larger
delays block the account until due. Missing or invalid delays block it for
the harness lifetime. Access failures stop immediately. An Elite lapse is
unavailable. Verify real limits and implement durable coordination across
processes, probes and restarts before any live work. No live quota inferred.

## J06V extension v1.1

2026-12-14. Evidence has four separate sources. The guide describes the list
route, bearer access, account limits, ID conventions and pound weights. J01–J06
and J06V tests use authored examples. The following observations come from
the operator's read-only Postman comparisons and their controlled mobile and
web actions. Codex did not reproduce them. The proposed installation policy
in [evidence contracts](jefit_evidence_contracts.md#j06v-review) has **no
operator approval**. No sample establishes a universal provider guarantee.

| Operator observation | Limit on inference |
| --- | --- |
| Elite account, read-only bearer PAT, both Unix-second bounds. Compared owner, sessions, exercises and sets privately with the website. Two dates yielded one workout and seven dates yielded four, 23 logs and 93 sets. Overlap agreed. | A one-day request unexpectedly returned no rows. ISO date strings also returned none. End inclusivity, provider timezone, DST, caps, pagination, cache and complete coverage remain unknown. |
| Only data → logs → log_sets arrays, coherent session pair, owner, parent IDs, dates and counts. | No terminal page, total or snapshot proof. Hidden custom logs remain possible. |
| Empty before and during recording, then one session and two sets after explicit save. Same routine on separate dates yielded 6 exercises / 24 sets and 2 / 12 after deliberate shortening. | No completion flag. No inference about all active workouts. No plan comparison or skipped rows. |
| Metric labels with individual pound loads. 79 sampled weighted sets were plausible after conversion and displayed kg were independently compared. | No authority for other metric conversions, maxima or unilateral factors. |
| Web edit replaced both warm-up set IDs. Mobile preserved the replacement IDs with slight pound drift. Owner, session pair and log stayed stable. Edit clock advanced by 148 then 143 seconds. | Different clients recalculated totals, record, time, rest and calories differently. Audit only. No universal ordering proof. |
| Explicit mobile deletion followed by the same query returned empty. A calendar personal-record indicator persisted. | Cache or separate metadata are possibilities. Neither absence nor that indicator proves existence, deletion, completion, zero training or a maximum. |

[SessionsReader](../pete_e/infrastructure/jefit_reader.py) uses only
`GET https://www.jefit.com/api/v2/user/sessions?startDate=<seconds>&endDate=<seconds>`.
Resolve both source-local midnights independently including the day after
the last requested date. Reject ambiguous or absent midnights. Locally
require all nested event dates in that half-open range. An edit clock can
lie outside it. The 366-date ceiling is local. Reject unknown envelope
fields, pagination hints, malformed JSON, mixed owners, duplicate identities,
bad parents, duplicate set indices and truncated trees. Never follow links.
Only the historical offline doubles use ISO queries and synthetic pages.

[Transport](../pete_e/infrastructure/jefit_https.py) uses fixed-host TLS,
a five-second socket timeout, a 20-second elapsed check during streaming
and a 1 MiB identity-encoded body limit. No redirect, cookie, proxy,
browser endpoint, environment PAT, tracing or automatic network retries.
The reader applies the J04 account budget, Retry-After and single shared
429/5xx retry, rechecking the protected PAT and exact scope before each
attempt under lease. Access failures including Elite lapse stop the read.
Empty, partial and stale responses confer no training coverage.

**Outbound traffic is hard-disabled.** A process-local rolling minute
budget cannot coordinate probes, workers or restarts. No verified account
rate, durable reservation or throttle deadline service exists. Before any
trial require a separate authorized command, durable shared limits including
retries and probes, protected scope verification and an approved bounded
protocol. Never enable networking for retained offline operations.

## J06T offline trial protocol

The v1.1 network refusal remains absolute. A separate [trial command](../pete_e/infrastructure/jefit_trial.py)
rehearses the following stricter proposal with injected synthetic ports.
No legacy probe, reader, sync operation or CLI can invoke it as a live read.

* Preselect two adjacent **known populated** historical dates, earlier first,
  in the exact profile and source IANA zone. Check all three midnight boundaries
  individually. Request each day then their union, using v1.1 seconds. A day
  unexpectedly empty ends this experiment immediately. Do not widen the range
  or substitute seven dates. Independent controls must be available for all
  three requests. No creation or editing to manufacture controls.
* Three attempts total. No additional probe, retry, detail, catalog or identity
  request. One 60-second command budget including admission, at most 20 seconds
  per send and never beyond grant expiry. The mock receives an absolute
  monotonic deadline. Reject late success. These are admission and acceptance
  limits. A future reviewed transport must also enforce cancellation during
  connect, headers and body, the existing five-second socket and 1 MiB stream
  limits, fixed-origin TLS and all v1.1 redaction rules.
* Validate every nested identity, timestamp, count and metric using strict
  projection. Restrict samples to metric-labelled weight and reps or reps
  logs with supported complete sets. Require independent comparison in
  memory for each result, then exact session-pair and tree agreement across
  the union. Order of sessions may differ. Even benign child drift stops
  this experiment. Neither agreement nor HTTP success certifies coverage.
* [PostgreSQL reservations](../pete_e/infrastructure/jefit_trial_ledger.py)
  serialize on the lifetime account. Count outstanding attempts and use a
  conservative rolling minute from result time. Commit before each send on
  a separate connection. Any outstanding attempt blocks the account. A 429
  ends the command and persists at least the entire decimal Retry-After
  delay from database time, including delays over 60 seconds. Invalid,
  oversized or absent delay blocks indefinitely. No automatic reset.
  A trusted verifier must supply the same independently established account
  budget across clients. No numeric provider limit has been established.
  All prospective clients including probes must coordinate before any live
  use. External clients must be quiesced or accounted for separately.

## J06L conditional operator invocation

The [operator runner](jefit_trial_operator.md) implements the J06T proposal.
It supersedes the earlier absence of a live adapter for this single
invocation. Existing protected_get still refuses before connection.
Only the separately composed [operator session](../pete_e/infrastructure/jefit_operator.py)
uses the fixed TLS exchange after checking the exact target, actor, PAT,
URL, ordinal, expiry, revocation and committed pending reservation. An
active Linux real-time alarm bounds the standalone process to 60 seconds
after approval and each exchange to at most 20 seconds, including DNS.
A hard stop leaves a charged pending reservation. No retry.

The operator confirms the provider-side scope for the exact supplied PAT,
owner, Elite and available budget independently. This is a local attestation,
not a new provider introspection endpoint. Counts for each day are multisets
of log and set counts per workout checked again on the union. No raw values
are retained. Successful agreement cannot prove complete days or resolve
all one-day anomalies. No live results were collected during implementation.

## J06L repeated child owners

Operator-supplied list JSON included user_id on logs and individual sets.
Validate every supplied child owner as a positive integer equal to the
already account-checked session owner, even when an intermediate log omits
its owner. Missing child fields remain compatible with earlier fixtures.
Explicit null, coercion and conflicting owners fail the whole read.
The audit projection keeps one canonical session owner. Trial overlap
comparison still checks the original parsed trees, including any repeated
fields. The strict trial now also rejects repeated set indices within a
log. No live headers, single-day query behavior or coverage inferred.

## J06A capture boundary

The [closed J06L trial](jefit_handoffs/J06L.md#operator-closeout--2026-12-14)
supports the tested London comparisons only. No new provider guarantee.
J06A reuses v1.1 validation for one fixed sessions GET over consecutive
closed source dates with an exclusive next-midnight upper bound. No retry,
pagination inference, write method or network default. The test transport
receives a validated prepared request. A future production adapter must
retain the single-hop TLS, size, timeout and redaction controls and pass
separate review. No activation is implicit in a successful local test.

## J06B authorized transport

The private production command can now compose the existing single-hop
exchange under the J06A lease and revision 48 reservation. Generic
protected_get remains closed. Validate the exact retained Unix-second URL,
read-only account proof and unexpired pending slot. Bound the streaming
deadline by remaining grant time and 20 seconds. Socket timeout and
response-size limits remain. No retries. On lost response preserve the
unresolved reservation. A 429 records the full numeric delay independently.
Unparseable delay blocks indefinitely. One-use trial controls are unchanged.
There is no new provider observation, completeness promise or numeric
provider quota. No deployment or read authorization follows from this code.

## J06C absolute exchange deadline

The one-shot production owner process bounds the exchange by the earlier
of 20 seconds and remaining database grant lifetime. Arm the Linux real-time
timer before connection setup. Retain the five-second maximum socket timeout.
Connect explicitly without automatic reconnect, then recheck the exact PAT
proof, UTC grant expiry and monotonic deadline before writing. Reject equality
at the deadline. Check through response headers and each body read. The
timer also covers blocked DNS, TLS, writes, headers and slow progress.
Reject competing or masked alarms, secondary threads and TLS key logging.
The isolated trial keeps its own timer. No offline command gains authority.

A hard alarm can terminate the dedicated process without returning a
receipt. An interrupted request may already have reached the provider.
Never infer that a timeout prevented transmission or refund its reservation.

## J06D local interpretation

Daily mode uses the same bounded data-only sessions request. The operator's
successful shadow comparison supports a local saved-activity inference for
the approved account and units. No new API guarantee follows. There is no
explicit finality bit. A rolling overlap can catch later saves and compatible
edits inside it. It cannot prove absence, deletion, uncached data, exhaustive
coverage or updates outside that interval.
