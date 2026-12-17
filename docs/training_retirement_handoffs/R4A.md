# R4A · Retire strength programming

[Handoff index](README.md) · [Draft #203](https://github.com/ricwheatley/Pete-Eebot/pull/203) ·
[Latest checks](https://github.com/ricwheatley/Pete-Eebot/pull/203/checks)

**Unmerged.** `feature/r4a-retire-strength-orchestration` starts at the
[R3](R3.md) merge `b7622a20`. Implementation `9137102`. No R4A deployment,
schema, credentials, cron or configuration changes. Revision 57 stays required.

## What changes

- Daily sync, coaching and messaging no longer construct strength episode,
  block generation or rollover services. Removed the test-week generator,
  assessment and training-max writers, manual percentage repair, lifecycle
  transitions, block creation, successor creation and Sunday rollover.
  The obsolete generation lock went with the writer. The job, profile,
  schema and delivery protections remain.
- The R2 denials still cover old clients, scripts and stored requests.
  Keep the read-only API PlanService separate from the deleted generation
  service. JEFIT owns the programme, including progression and deloads.
  Sunday 20:30 still sends the weekly message.
- Retained episodes, cancelled stages, decision traces and assessments
  are readable by persisted owner. Inconsistent stage and plan ownership
  fails closed. A changed source revision invalidates a historical maximum
  without recomputing it or borrowing another profile's evidence.
- The routine code can still assemble a single explicit week in isolation.
  Only tests combine sample weeks. Low-level persistence, historical schemas,
  analytics, safety rules, manually reported completions and evidence
  validation remain. No historical rows or applied migrations changed.

## Verification

Local unit and contract run passed 2,301 tests with one existing VO2max skip
and nine SDK warnings. 104 guarded PostgreSQL tests passed. After tightening
historical ownership checks, rechecked 31 PostgreSQL cases including the R3
restore and mismatched plan links. Initial CI found a report test mocking the
removed rollover method. The test now checks its absence, guards daily
automation and retains the SQL write detector. All 15 focused report and
retirement cases passed locally. Ruff, repository formatting checks, mypy,
worker tests and secret scans passed. Check GitHub on the latest head.

```bash
python -m pytest -q -rs -m 'unit or contract'
python -m pytest -q --run-postgres tests/integration/test_{strength_programme_integration,profile_strength_evidence_integration,scoped_strength_facts_integration,wger_evidence_integration,coordinator_prescriptions,equipment_integration,w04_performance,workout_switch,profile_commands_integration,training_retirement_r0_postgres,training_retirement_r3}.py
python -m pytest -q --run-postgres tests/integration/test_coach_reports_postgres.py tests/test_training_retirement_r4a.py
node --test integrations/chatgpt/test/worker.test.js
ruff check pete_e tests scripts
python -m mypy
```

Use [guarded disposable databases](../testing.md) with synthetic rows and
fake transports. Retire tests for deleted writers alongside them. The
[retirement contracts](../../tests/test_training_retirement_r4a.py) cover
replay before construction, removed interfaces and direct SQL writes.
Historical fixtures still exercise the real mapper, database constraints,
load, equipment, rest, scoped evidence and preview paths. These checks
cannot establish private production data, migration success or delivery.

## Before release and recovery

1. **Next task** — On [Release checks](R0_release.md) verify the R3 running
   revision, readiness, local backup, installed schedule and revision 57.
   Reconcile retirement counts and remaining active plans, episodes and
   unassigned cycles. Investigate outstanding jobs and any profile still
   depending on Pete programming. Check private scripts for removed imports.
2. Review CI and obtain separate merge approval. The main push can start
   deployment. No manual R4A setup. After release verify the new SHA,
   database revision, schedule and counts. Check Today, Plan, history and
   coaching reads. Observe normal weekday, Sunday and cycle boundaries.
   Never force a send. Leave unobserved events pending.
3. Prefer a reviewed forward repair. Reverting only R4A to R3 code retains
   revision 57 and R2 command denials but brings back internal writers.
   Check jobs, ownership and delivery receipts first. Never revert to the
   R2 manifest against revision 57, edit the ledger or replay uncertain work.

## Next development scope

After R4A merge and release verification, trace shared readers before R4B.
Separate observed running and strength trends, load checks, recovery advice
and historical explanations from routine assembly, exercise selection,
running prescriptions, programmed deloads, weekly calibration and automatic
load adjustments. Inspect the remaining validation workflow, coordinator,
progression service and calibration persistence. Keep flags, templates and
remaining general wiring cleanup for R4C. Native AI stays parked.
