# R4C · Remove planner wiring and difficulty grants

[Handoff index](README.md) · [Draft #205](https://github.com/ricwheatley/Pete-Eebot/pull/205) ·
[Latest checks](https://github.com/ricwheatley/Pete-Eebot/pull/205/checks)

**Unmerged.** Branch `feature/r4c-retire-programming-wiring` starts at the
[R4B](R4B.md) merge `1f51eb3e38e03ef18b0ffac8529c84b9a26dea7f`.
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

1. **Next task** — Check [Account → Release checks](R0_release.md) against
   R4B. Verify the full running SHA, readiness, revision 57, backup, schedule,
   retirement counts, active plans and episodes, unassigned cycles and
   outstanding failed jobs. Resolve any profile still using programming
   or private scripts importing removed code or invoking reassessment.
   These checks are pending. GitHub checks cannot establish deployment.
2. Review #205 and obtain separate approval before merging. Main may
   auto-deploy. No manual server configuration needed. Recheck the release,
   Today, Plan, history, coach state and both reports after installation.
3. Prefer a reviewed forward fix. Reverting only R4C to R4B restores the
   removed settings and manual grant path. R2 denials and revision 57
   remain. Never run R2 on revision 57. Review receipts and job state
   before recovery. Never replay uncertain jobs or force sends.

## Next scope

After approved merge, R5 inventories retained data and compatibility fields
with their owners. Check feeds, the approved schedule, dated recovery evidence
and absence of legacy targets or cycle changes. Record live daily, Sunday
and block-boundary checks as pending until observed. No destructive schema
cleanup. Native AI stays parked.
