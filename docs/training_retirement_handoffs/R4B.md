# R4B · Remove routine generation and automatic load changes

[Handoff index](README.md) · [#204](https://github.com/ricwheatley/Pete-Eebot/pull/204) ·
[Latest checks](https://github.com/ricwheatley/Pete-Eebot/pull/204/checks)

**Merged** at `1f51eb3e38e03ef18b0ffac8529c84b9a26dea7f` from
`feature/r4b-retire-routine-generation` based on [R4A](R4A.md) at
`eec529e2`. Implementation `fc0287d`, final head `0ea6b8df`. PR checks,
[main CI](https://github.com/ricwheatley/Pete-Eebot/actions/runs/50085261659)
and [secret scan](https://github.com/ricwheatley/Pete-Eebot/actions/runs/50085261817)
passed. Running release and scheduled delivery remain unverified.
No migration, configuration, credential, scheduling or deployment change.

## What changes

- Removed the routine factory, exercise selection, running session builder,
  programmed deloads, constraint rewrites and generated exercise targets.
  Removed weekly calibration, progression and the application and SQL paths
  that changed weights, sets or reps in reserve.
- JEFIT owns the four-week programme. Even an old calendar or stale context
  cannot set the compact coach state's compatibility boolean to true.
  Legacy plan context keeps its stored week, with unknown phase and no
  predicted deload. Morning and weekly report shapes stay compatible.
- A jump in recorded distance or a recovery dip can still trigger caution.
  The morning guidance carries severity and reasons. The report safety
  gate still sees the warning. No replacement session or adjusted load is
  produced. The readiness assessment retains observed volume comparisons
  and evidence hashes without creating a ledger entry.
- Preserved ownership and cutover checks, measured strength and running
  history, safety bounds, goal reads, decision traces, equipment and rest
  evidence, manual completion records and normal delivery. R2 command and
  replay denials remain in force.

## Verification

Local unit and contract run passed 2,252 cases with nine Dropbox SDK warnings.
A follow-up 31-case run includes the added severe recovery case. Obsolete
generator and writer tests went with their implementations, including the
skipped VO2max generation test. New [retirement tests](../../tests/test_training_retirement_r4b.py)
guard the absent writers, calendar behaviour and safety warnings.
83 guarded PostgreSQL tests passed. A further 34 cases with overlap passed,
including changed Wger evidence, owner isolation and unchanged historical
loads. Synthetic rows exercise the real mapper, equipment, rest, migration,
coaching and preview paths. Ruff, 59-file format check, mypy, ChatGPT worker
and secret checks passed. Check the latest PR head separately.

Use [disposable PostgreSQL](../testing.md), fake transports and synthetic data.

```bash
python -m pytest -q -m 'unit or contract'
python -m pytest -q --run-postgres tests/integration/test_{w04_performance,coordinator_prescriptions,equipment_integration,coach_reports_postgres,readiness_adjustment_integration,postgres_integration,plan_persistence_integration,workout_switch,wger_evidence_integration,training_retirement_r0_postgres,training_retirement_r3,scoped_strength_facts_integration}.py
node --test integrations/chatgpt/test/worker.test.js
ruff check pete_e tests scripts
python -m mypy
```

## Release checks and recovery

1. **Next task** — Verify R4B in [Account → Release checks](R0_release.md).
   Check running SHA, readiness, revision 57, backup, schedule, retirement
   counts, active plans and episodes, unassigned cycles and failed jobs.
   Resolve any profile or private script that still depends on programming.
   These live checks remain pending.
2. Main may auto-deploy. No manual setup. Check the deployed revision, Today, Plan,
   history, coach state and both reports. Observe normal daily, Sunday and
   cycle-boundary deliveries without forcing sends.
3. Prefer a reviewed forward fix. Reverting only R4B to R4A restores
   internal programming code while keeping revision 57 and R2 denials.
   Review job state and delivery receipts before recovery. Never downgrade
   to R2 against revision 57 or replay uncertain jobs.

## Next scope

[R4C](R4C.md) covers remaining generation context registration, planner flags,
templates, CLI aliases, duration help and the manual difficulty reassessment
path. Manual difficulty grants cannot select exercises or change loads
after R4B. The low-level full-plan persistence methods remain for historical
fixtures without a runtime caller. Trace their tests and shared validation
before further cleanup. Keep completion evidence, scoped reads, compatibility
guards and applied migrations. Native AI stays parked.
