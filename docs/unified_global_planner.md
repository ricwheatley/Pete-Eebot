# Unified weekly planning

> Historical design record. [R4B](training_retirement_handoffs/R4B.md)
> retired routine generation. JEFIT controls the current programme.

[Profile rest](profile_rest.md) follows finalized template slots and is
frozen on owned save. The week trace records effective rest separately
from load and performance. Snapshot v1 and coordinator budgets are unchanged.

[W04 performance targets](exercise_performance_contracts.md) apply after
effective set selection and before owned persistence. The weekly budget uses
logical sets. Physical side entries are created at export. Snapshot v1 and
the existing running and fallback policies remain in force.

[17b](refactor_handoffs/17b.md) introduces planner version
`unified_load_coordinator_v2` for newly generated 5/3/1 blocks. The input
contract remains [snapshot v1](plan_generation_context.md). Coordination
across running and strength gives no permission to read another athlete.

## One selection per generation

[Composition](../pete_e/application/composition.py) supplies the assembler to
[PlanService](../pete_e/application/services.py). The service checks the
command receipt first, then snapshot identity, calendar and loaded maxima.
[PlanFactory](../pete_e/domain/plan_factory.py) creates a fresh coordinator
per block. [Evidence projection](../pete_e/domain/coordinator_evidence.py)
reads the same frozen inputs once for all four budgets. The optional legacy
`ContextAssembler` remains a separately tested adapter. Production never
calls it or discovers replacement sources when evidence is insufficient.
Direct factory calls without a snapshot use explicit missing-snapshot defaults.
[18](compatibility_retirement.md) excludes unassigned history and settings
goals for all persisted selections. Only an explicit command or managed owner
can persist those inputs. Existing baselines and trace identifiers survive.

The inclusive cutoff precedes both plan start and any retained command day.
All weeks share it. Running durability, race proximity and recovery use that
anchor even for a future block or assessment week. The assessment retains its
AMRAP prescription and runs outside weekly coordination. Existing 180-day
history and 28/90-day running summaries remain available to RunningPlanner.
The coordinator separately checks recent eligibility. Historical running
capacity can influence the template when recent load is unknown.

## Evidence and budget

* Use the most recent usable percentage scores within seven complete days,
  averaging one HRV recovery score and one battery/recovery score when both
  exist. Divide by 100. Zero is valid. Raw HRV milliseconds are never a score.
  For raw health history use the existing validation comparison of seven-day
  resting HR, sleep or HRV with dynamic baselines. Require a comparable metric.
  Map none, mild, moderate and severe to 0.7, 0.5, 0.3 and 0.2 respectively.
  These are bucket representatives labelled `recovery_proxy`, not measured
  readiness. Irrelevant fields alone are unsupported.
* Sum represented structured run minutes over 14 inclusive days, requiring
  known durations and a recent running source. Row age of seven calendar days
  or more is stale for health and running. Sum external kg × repetitions
  through the [leased strength port](scoped_strength_facts.md) over the same
  dates and zone. Seven elapsed days since successful source observation
  governs strength freshness independently of workout age. Omitted, partial,
  failed, stale, empty or unknown-load evidence cannot establish zero work.
  A represented known zero external load remains valid.
* Weekly load is a planning estimate, `(minutes + external kg / 100) / 2`.
  Require both inputs. It assumes two representative weeks and does not
  estimate unobserved sessions or certify Apple coverage. No exact comparison
  plan is selected here, so adherence remains unavailable. No completion,
  assessment validity or grant follows from a budget.
* Missing readiness and load stay null in the trace with separate fallback
  flags. Only the budget uses 0.5 and 80 respectively. A known zero load uses
  the 40-point floor. Multiply by 1.10 at readiness ≥0.7, 0.95 at ≥0.4,
  otherwise 0.75. Bounds are 85% and 115% of target. Build weeks 1–3 use
  55% run share, deload week 4 uses 45%, and the engine supports 65% for an
  explicit peak. Low readiness caps run share at 50%. Shares are advisory.
  Confidence starts at 0.95 and falls 0.15 per limitation with a 0.2 floor.
  Flag missing inputs or fewer than seven health rows, two runs or two
  strength day/exercise groups. Confidence describes evidence sufficiency.

## Effective prescriptions

[W03](profile_equipment.md) resolves raw owned percentage loads after
coordination in the plan transaction. The week trace records both values.
Calibration history and daily export overrides have separate audit records.

The [coordinator](../pete_e/domain/unified_load_coordinator.py) counts each
scheduled main lift with its warmups, assistance and core as one session.
Each structured run is another. Blaze and mobility remain fixed outside
this budget. Four lifting slots plus up to five runs give a nine-session
ceiling. This is a template assumption, not an athlete availability model.

1. Lower-body main sets cost 1.8 points, other sets 1.2. A structured long
   run costs seven points below 10 km and eight from 10 km. This distance
   threshold approximates higher demand and makes the existing eight-point
   rule reachable. Cap the two assistance slots together at four sets on
   squat and deadlift days. Reduce the larger slot first, breaking ties in
   template order, retaining at least one per exercise. Two threes become
   two twos. Leave main progression, core, episode selections and difficulty
   intact. Remove the corresponding stress from the estimate.
2. Structured intervals and tempo cost six points. With a main set at ≥85%
   of training max, substitute the existing moderate steady template (35 min,
   9.9 km/h) at four points. Replace both comment and structured steps.
   Other ordinary runs cost four. Text does not classify intensity.
3. With known readiness below 0.7 the bilateral factor 0.85 changes estimated
   stress only. No prescription change or export note follows from it.
   The existing independent readiness and daily export adjustments still apply.
4. Spacing can remove eligible optional hard runs within one calendar day
   of heavy lower-body work unless overridden. Required factory sessions
   survive. Reserve all required stress and slots before admitting optional
   sessions in descending stress order. Required work can exceed either cap.
   The existing experimental relaxed-spacing flag affects spacing alone.

## Verification and operation

Use authorized week traces. Compare `assemble_context` snapshot digest, cutoff,
source states and fallbacks with `compute_budget`, candidate counts and
`finalize_week.prescription_changes` in the final event payload. Only surviving
row differences produce change records and export annotations. Traces describe
generation. Subsequent readiness edits can change effective rows. Never replay
a prescription or authorize a provider operation from diagnostics.

PlanMapper and the existing writer store projected sets as both initial and
baseline sets, plus structured run instructions. Day/week previews select the
exact active plan and calendar interval. Old SQL functions can mix later weeks
and omit details, so the DAL reads these rows directly. Wger uses effective
rows for repetition configs and run comments. Only the operator-attested
immutable legacy slot executes. See [offline proof](testing.md).

Drain workers before switching application versions. Check the first newly
authorized block against its trace, previews and offline payload. Existing
plans, commands, episode assignments, reports, import receipts and export
intents remain intact. Roll back by draining again and restoring 17a. Its
preview limitation returns. Do not regenerate a saved plan or resend an
ambiguous provider write. Use [exact-ID recovery](wger_export_contracts.md).
No schema migration, historical rewrite or live rollout is part of 17b.
