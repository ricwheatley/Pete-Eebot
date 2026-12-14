> Historical design record. For current strength sources and operations, see [JEFIT operations](jefit_read_operator.md).

# Profile-owned Wger evidence and assessment inputs (14)

[W06](refactor_handoffs/W06.md) checks side attribution before and after publication.
A staged slot cannot supply a side. Subsequent publication leaves that
observation unchanged on command replay. A new import may resolve a side
from a matching published entry. A conflicting routine ID still prevents
attribution, even when the slot ID matches.

[W04 outcome eligibility](exercise_performance_contracts.md#outcome-eligibility)
supersedes the repetition-only baseline below. Revision 41 retains the rule,
seconds and slot reference on new accepted observations. Exact journal matches
supply prescribed side only. Gaps include incompatible rule and unit combinations.

15 now supplies [explicit reported completion and scoped difficulty](strength_completion_contracts.md).
Operator reports establish exact owned prescription completion; Wger observations
remain separate performance evidence. No provider/export mapping supplies completion
authority, no historical row is attributed, and all existing rollout gates remain.

Deliverable [15](scoped_strength_facts.md) now supersedes this record's
remaining derived-consumer and TM-eligibility sections. Every persisted profile
excludes null-owned TMs; exact retained assessment revisions control eligibility.
Scoped workload/comparisons/reporting use explicit availability, while new
personal unlocks use scoped reported-completion grants with explicit unavailable inputs. The following sections
retain 14's evidence foundation; all raw/retry/source gates remain applicable.

The [delivery plan](refactor_delivery_plan.md) owns sequencing and rollout gates.
This contract replaces the global reconciliation and managed lift-input gaps in
W01/W02/13a. [Provider identity](provider_connection_contracts.md),
[export authority](wger_export_contracts.md), [profile authority](profile_authority_contracts.md)
and [performance semantics](exercise_performance_contracts.md) remain applicable.
API v2, the checked-in 2.5.0 schema and pinned upstream 2.5 remain the baseline.
Deployed behavior and automatic Wger account discovery remain unverified.

## Source selection and retained history

Operational ingestion carries the Wger client's immutable `ConnectionAccess`
binding: connection UUID, persisted profile, attested numeric account ID,
installation UUID/canonical URL and source timezone. The source lease covers
fetch, normalization, catalog identity reads, reconciliation and failure recording.
Default changes cannot redirect this operation. Missing/disconnected/inactive
sources or credentials fail without another account, global credentials or null
ownership. The DAL rejects unbound and secondary-source reconciliation.

Only the immutable legacy Wger slot executes. The foundation can represent
overlapping sources offline, but **additional accounts remain disabled** after 14:
catalog selection and remaining derived/consumer gates still require work. A
disconnected legacy slot does not release execution to another account. Sharing,
transfer, silent rebinding, installation replacement and historical attribution
remain unsupported.

Existing `wger_logs` rows are retained unchanged as unproven legacy history. New
bound imports write separate evidence tables and never adopt, overwrite or delete
those rows. Binding, current defaults, dates, routine names, export mappings and
known plan IDs cannot supply missing historical source provenance. Fetching old
dates anew through the bound account creates new observations with that fetch's
provenance; it does not reparent the old database rows.

## Durable evidence and remote identity

Revision `20260908_wger_owned_evidence` uses the
[authoritative migration runner](schema_management.md).

| Persistence | Meaning |
| --- | --- |
| `wger_evidence_installations`, `wger_evidence_sources` | Immutable source identity with composite provider-registry and installation/URL constraints. Independent of export-object authority. |
| `wger_evidence_keys` | Permanent reservation of installation/resource-table/integer ID to its source. `workoutlog` and `workoutsession` have separate namespaces. |
| `wger_evidence_imports` | Immutable fetch window, observation time, completion/status, raw successful response and omission diagnostics. Failed attempts record unavailable coverage without claiming a complete response. |
| `wger_evidence_rows` | Immutable normalized accepted or omitted log revisions, source-owned session references, source numeric exercise ID and verified exercise UUID where supported. |
| `wger_evidence_current` | One current revision per connection/log ID. Reconciliation changes these pointers; original revisions survive. |
| `wger_evidence_days` | Latest attempt for each source/local date and explicit invalidation when a known log moves from an older window. |
| `wger_strength_assessments`, `wger_strength_assessment_inputs` | Immutable input/coverage snapshot, result values and exact chosen log revisions, linked to the owning plan/profile/source. |

Identical log/session IDs on different installations remain distinct. Identical
IDs in different resource tables are distinct. On one installation, another
account cannot claim an already reserved table/ID, even after its current pointer
was deleted. FK constraints prevent cross-source current pointers, sessions and
assessment inputs. Set numbers remain reconstructed within a source/day/exercise;
they are ordering information, not remote identity, prescribed sets or sides.
Moved logs can leave gaps in old reconstructed numbers; readers retain their order.

The bound importer reads each accepted exercise's `/exercise/{id}/` UUID on its
selected installation and requires the same local catalog UUID before persistence.
Reads also reject an accepted observation whose numeric catalog ID has since been
removed/reused for another UUID. There is no name lookup, remapping or historical
metadata inference. Unsupported exercises need no local catalog row and retain
their source-scoped numeric ID; their UUID may remain unavailable. Session IDs are
references observed on logs, including omissions. Session metadata is not fetched,
and no session dates, notes, routine ownership, side or prescription linkage is
invented from those references. Raw successful logs retain fields that the
repetition projection does not understand; W04 owns semantic adoption.

## Reconciliation, failures and availability

A successful response atomically replaces current pointers only for its source's
inclusive local-date window, including empty and all-skipped imports. Other dates,
profiles, connections and legacy rows survive. A returned ID that moved into this
window also removes its stale pointer at an older date under the same source. That
old day's coverage becomes unavailable until explicitly fetched again. A moved
log outside the requested response cannot be discovered automatically; its new
date requires a fetch covering that date.

All normalized rows, omissions, key reservations, raw response and day pointers
commit together. Unknown accepted exercises, mismatched UUIDs, conflicting IDs,
malformed accepted values or persistence failures cannot partially replace a
window. Owned persistence requires positive numeric provider IDs and rejects
duplicates across accepted and omitted rows. This tightens the permissive old
normalization-only fixtures for the pinned provider's integer-ID contract; it
does not change repetition normalization or provider output.

Bound workout pagination requires object pages with a list of results and an
explicit next-page field, and verifies pagination counts when supplied.
Malformed/partial-page failures cannot silently become
an empty successful import. Existing pagination origin/cycle/page guards remain.
Provider pagination is not a transactionally consistent server snapshot: activity
edited during pagination and deployed filter completeness remain provider limits.

Source failure recording occurs while its lease remains held. It retains the last
current rows but marks the attempted days unavailable. If the database itself is
unavailable, even the failure marker may fail; the operation still fails and no
freshness/completeness claim is returned. Disconnect or inactivity before lease
acquisition does not alter retained coverage, and operational reads still refuse
that source. A downstream legacy-view refresh failure preserves the committed
owned import and returns separate Database failure status.

Fresh fetch retries create new immutable observations while keeping one current
pointer per source/log. Exact import-UUID retries accept only their retained
source/window/raw response and omissions; they never republish an older snapshot
over a newer window. Assessment retries use deterministic input/result identity
and write results/TMs in one transaction. A failing lift cannot leave earlier
lifts partly updated. Raw imports, identity reservations and input snapshots are
retained without an automatic purge; future retention/erasure needs explicit policy.

`WgerLiftEvidence` carries rows and persisted coverage for the requested exercise
IDs. Every requested date must have a complete, non-invalidated observation;
missing/failed coverage or catalog mismatch is `unavailable`. In the selected
exercise scope, accepted repetitions plus omissions are `partial`, all timed/
distance omissions are `unsupported`, and missing/nonpositive repetitions are
`unavailable`. A complete window without represented rows is `empty`. **Empty is
not zero total activity**, and an old W02 `ok`, skip count, transient summary or
dry-run is not durable evidence. Omitted rows outside the requested window remain
diagnostics, not authority to replace their dates.

Null load remains unknown; zero external load remains a measured zero external
load. Neither implies zero bodyweight work. TIME/DISTANCE remain unsupported,
and W02 production performance rules remain unknown-only. No duration, laterality,
load-equipment, rest, coaching formula or provider-output algorithm changes here.

## Managed assessment and calibration

`StrengthTestService` first validates the persisted assessment plan/episode/stage
contract. `wger_evidence_for_plan` selects the connection from the stored plan
owner and holds source, plan and linked stage/episode leases while input selection
and writes execute. The service revalidates linkage under those leases. It never
uses diagnostic metadata, a global latest test, legacy logs or another owner as
evidence authority.

Assessment requires complete repetition evidence for its existing seven-day test
window. Partial/unsupported/unavailable inputs fail before writes; a scoped empty
window reports `lifts_updated=0` and `evidence_status=empty`, without writing zero
TMs. The existing preferred-date/best-set/Epley/90%/2.5 kg formulas and rep limits
are unchanged. Null/zero loads are still ineligible for this positive-load AMRAP
calculation. Before writing, persistence rechecks the exact current input snapshot,
plan owner, selected log IDs and computed values. Composite FKs retain source and
plan provenance. Export mappings are never consulted.

`ProgressionService` uses the same plan-owned source lease. Its scoped lookback
starts at that source's earliest retained observation day and ends before the
target week; uncovered dates or omissions prevent calibration. This retains all
available owned history, with an explicit observation cutoff. The adapter supplies
the existing formula's `weight` input from `weight_kg`, preserving unknown loads
by withholding that exercise's calibration. Before target writes, the repository
rechecks the evidence, every workout's persisted plan/profile and its previous
target value in one transaction. It does not change the domain formula.
Null-plan calibration remains an explicit legacy lane; missing ownership markers
fail. Broader calibration/derived-fact freshness and consumer policy belong to 15.

`load_lift_log(profile_id=...)` reads only the selected source with durable coverage
checks and never unions legacy history. Omitted/null `profile_id` reads only the
retained `wger_logs` lane. Managed decisions use the leased evidence port, not this
compatibility dictionary reader. The local lift-history helper accepts explicit
profile/window arguments. Its legacy append helper has no operational caller;
the old null-log DAL writer grants no owned evidence authority.

## Historical managed results and TMs

No pre-14 profile-owned result or TM has provable source provenance in the old
schema. The migration therefore conservatively retains **every owned result/TM**
and copies its original row into immutable `strength_evidence_quarantine`, with
reason `pre14_source_provenance_unproven`. It does not trust source labels, names,
plan ownership, current bindings/defaults or export history to exempt a row.

`source_assessment_id` starts null. Profile TM readers exclude owned rows without
that provenance, so the old values cannot silently continue as authoritative
managed maxima. [15](scoped_strength_facts.md) excludes null-owned maxima for every
persisted profile. [18](compatibility_retirement.md) retains only separate local legacy use. Existing compatibility owned-write ports can retain
unverified values but cannot overwrite a verified result/TM; they do not make a
value eligible. The only operational managed writer is the atomic assessment path.

There is no automatic migration-time recomputation or operator "trust this ID"
shortcut. To establish new usable owned results, explicitly fetch the assessment
window through the bound account and run the existing managed assessment workflow
while its episode/stage is eligible. Unrecoverable or inactive historical episodes
retain quarantined history; new assessments are the supported way forward. A new
verified result can replace an operational retry key, while the original quarantine
record and all new assessment snapshots remain retained. Already-created plans
are not rewritten. Subsequent observation corrections retain prior verified
assessment snapshots; freshness/recomputation eligibility for those scoped derived
facts and remaining consumers belongs to 15.

## Remaining consumers and rollout

The composition, explicit connection ingest CLI, daily sync, workout-sync CLI and
orchestrator all reach the bound ingestor. Step 15 restored eligible profile evidence and step 16
replaced the interim global command gates with retained authority.

Legacy views, including `actual_muscle_volume`, retain historical data.
New owned imports feed [scoped facts](scoped_strength_facts.md) separately.
[Explicit profile commands](profile_command_contracts.md) derive the import UUID
from the exact target, connection and date window. A committed complete import
is reused under the source lease without a second fetch or freshness extension.
A failed or partial observation cannot establish coverage. The [17b coordinator](unified_global_planner.md) consumes the leased load summary.

W03/W04/W05 are unchanged. See [14's handoff](refactor_handoffs/14.md) for exact
checks, migration/rollback limits and prerequisite conclusions.
