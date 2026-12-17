# R4C · Remove planner wiring and difficulty grants

[Handoff index](README.md) · [#205](https://github.com/ricwheatley/Pete-Eebot/pull/205) ·
[Latest checks](https://github.com/ricwheatley/Pete-Eebot/pull/205/checks)

**Merged and deployed.** Branch `feature/r4c-retire-programming-wiring`
started at [R4B](R4B.md) merge `1f51eb3e38e03ef18b0ffac8529c84b9a26dea7f`.
Head `58d4f65` merged at `d070d7b047a594be53e350ea497fb74919f25dc8`.
PR checks, [main CI](https://github.com/ricwheatley/Pete-Eebot/actions/runs/50091165089)
and [secret scan](https://github.com/ricwheatley/Pete-Eebot/actions/runs/50091165124)
passed. See [R5](R5.md) for owner verification and pending observations.
Schema revision 57 stays required. No migration, dependency, credential,
backup, schedule or deployment change.

## Implementation

- `b112554` removed the planner registration, experiment parser, strength
  template, catalogue seeders and plan-duration help. Startup ignores
  [nine obsolete keys](../planner_feature_flags.md). Other unknown dotenv
  keys still fail validation. R2's retired script names, HTTP input checks,
  authentication, confirmation and replay denials remain in place.
- `c24a890` removed `strength-completion reassess`, grant writers and
  unlock calculations. Kept observed strength trends, scoped completion
  review, recording, corrections and historical grants. JEFIT controls
  prescriptions and the fixed four-week cycle.
- `8466ff4` separated goal and observation provenance from planner snapshots.
  Startup loads neither snapshot module. Old v1/v2 serialization preserves
  the original eligibility bit for hashing. Diagnostics always report
  loaded planning unavailable. Historical stages retain their stored dates
  and slots. The low-level full-plan save methods serve fixture and mapper
  contracts. [R4B tests](../../tests/test_training_retirement_r4b.py) check
  that runtime code never calls them.

## Verification

At `8466ff4`, 2,239 local unit and contract cases passed with nine Dropbox SDK
deprecation warnings. All 101 targeted [disposable PostgreSQL](../testing.md)
cases passed, including upgrade, owner isolation, corrections, lost responses,
disconnect and retained history. Synthetic data and fake sends only.
Ruff, the 59-file formatting check, incremental mypy, ChatGPT worker and
secret scans passed. Verify the latest PR head and CI separately.

```bash
python -m pytest -q -m 'unit or contract'
python -m pytest -q --run-postgres tests/integration/test_{strength_programme_integration,coordinator_prescriptions,profile_commands_integration,strength_completion_integration,scoped_strength_facts_integration,workout_switch,training_retirement_r0_postgres,training_retirement_r3,coach_reports_postgres,postgres_integration}.py
node --test integrations/chatgpt/test/worker.test.js
ruff check pete_e tests scripts
python -m mypy
```

## Release and recovery

The owner confirmed the R4C build, healthy readiness, matching schedule
and compatible revision 57. Earlier failed scheduled attempts predate R4C.
Continue [R5 verification](R5.md) without retries or forced sends.

Prefer a reviewed forward fix. Reverting only R4C to R4B restores the
removed settings and manual grant path. R2 denials and revision 57
remain. Never run R2 on revision 57. Review receipts and job state
before recovery. Native AI stays parked.
