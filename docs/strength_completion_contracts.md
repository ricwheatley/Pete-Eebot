# Reported strength completion and scoped difficulty (15)

[W04](exercise_performance_contracts.md) keeps one report per logical
workout. Both sides are part of the same per-side prescription. Review the
stored UUID, seconds or reps, sides and load before reporting. Provider slots
and logs grant no completion or unlock authority.

Decision date: 2026-09-09. The user asked to continue after the recommended
explicit-confirmation approach was presented. Completion is **operator-reported**;
Wger observations do not certify it. This is a new local reporting workflow, not
historical attribution or a change to repetition/provider-output algorithms.

## Evidence boundary

The checked-in API v2 / 2.5.0 schema has nullable routine, iteration, slot-entry
and target fields, and no prescription-completion assertion. In pinned upstream
2.5, saving a log can automatically create a session. A session reference, end
time, target field or export mapping therefore does not establish completion.
See the pinned [log model](https://github.com/wger-project/wger/blob/c1fca6bdf77d8ed80048d1b73a8da80cf36ee751/wger/manager/models/log.py),
[session model](https://github.com/wger-project/wger/blob/c1fca6bdf77d8ed80048d1b73a8da80cf36ee751/wger/manager/models/session.py)
and [serializers](https://github.com/wger-project/wger/blob/c1fca6bdf77d8ed80048d1b73a8da80cf36ee751/wger/manager/api/serializers.py).
These are public-source observations, not live-provider verification.

The retired difficulty query counted a planned exercise row whenever any log had
the same date/exercise. One log could satisfy multiple rows/plans. Its variables
called these rows sessions; they were never counts of completed workout days or
checks of prescribed sets, repetitions or load. That query remains legacy material.

A new report names an exact persisted profile, plan, week and workout row, and
the complete prescription/catalog snapshot reviewed by the operator. `completed`
asserts that the prescribed work in that snapshot was completed, with an explicit
performed date; `not_completed` asserts it was not completed in full; `unknown`
withdraws certainty. Partly performed work can be reported as not completed, but
missing Wger repetitions never generate that report. The operator supplies a
reason and acts through the existing owner/profile-management authority.

Review and record are separate local operations. Recording rechecks ownership,
activity, the exact reviewed snapshot and the expected previous report under
locks. A completed report must also pass the existing prescription validator;
an assertion cannot make invalid sets or missing loaded targets valid.
A fixed request UUID and identical content retry returns the retained
report without republishing it over a correction. Reusing an ID with different
content fails. Every report and correction is retained; current pointers are
scoped to the exact profile/workout. No default or new provider binding creates
reports. No remote Wger relationship is inferred or written.

## Rule and eligibility

New selections use the exact profile's earned cap, initially 2. Shared catalog
eligibility remains shared; a stored `programmed_difficulty` must exist for a
planned row to enter the completion rule. Current metadata cannot invent its
historical programmed difficulty. Stable episode assignments remain prescriptions
and are never rewritten or treated as unlock evidence.

The existing numerical rule is retained:

- Count eligible prescribed **exercise occurrences**, not workout days, in the
  preceding 26 weeks, ending the day before the evaluation cutoff. Include exact
  owned plan rows only. Overlapping owned plans retain their separate row identities.
- First increase, 2 to 3: at least 365 days since the earliest eligible owned
  strength observation, at least 24 reported completed occurrences, completion
  ratio at least 0.75, and at least three non-declining exercises.
- Later increases: at least 56 days since the previous eligible unlock, at least
  eight reported completed occurrences at the current cap, and ratio at least
  0.75. Increase one level, maximum 10.
- Non-declining performance retains the first/last observed exercise-day external
  volume comparison, or repetitions when both known external volumes are zero.
  Unknown load cannot become zero. This separate observation-based comparison
  makes no claim that those logs completed a particular prescription.

Every denominator occurrence needs a current report matching its exact snapshot;
unknown/missing/changed reports withhold a new unlock. Reports after the evaluation
cutoff do not prove completion before it. Historical dates supplied by an operator
are explicit reports, not dates inferred from logs. All comparison observations
must satisfy source ownership, coverage, UUID and seven-day fetch-freshness checks.
The earliest-history observation is also checked; a binding date is not history.
Future generation dates cannot make future activity available.

Unlock grants retain their exact reports, prescription snapshots, source identity,
observation revisions/coverage, evaluation date, predecessor and computed inputs.
Historical grant eligibility is revision-based, like retained assessments. An
operational selection also requires fresh, available inputs for its current
evaluation window; otherwise its effective cap is 2 with explicit unavailability,
even when the historical grant remains retained and revision-valid. Changed reports, prescriptions,
catalog inputs or observation revisions make the affected grant chain ineligible.
Exact import-ID retries preserve eligibility. Ineligible history remains retained,
new selections use cap 2 with `reassessment_required`, and existing prescriptions
remain stable. An explicit scoped reassessment replays the retained grant cutoffs
with current reports and freshly observed inputs, atomically replacing only the
profile's current grant chain. It may reduce current eligibility; it never edits
old grants, reports, episodes or TMs. An unavailable reassessment changes no pointer.

Only the immutable legacy Wger slot can evaluate operational difficulty; local
reports do not activate additional accounts. Disconnection, inactivity, failed
reads or incompatible day conventions cannot select global facts or another source.
No calendar-only episode transition, coordinator wiring or prescription propagation
changes are included; those existing boundaries remain in their assigned stages.

## Onboarding and repair

Every persisted profile still needs current owned maxima for all four main lifts.
Both the normal percentage generator and the assessment-week generator validate
them before plan persistence. Thus a new profile without owned maxima cannot
bootstrap through the existing loaded assessment generator. No arbitrary maxima,
historical adoption, null-owned fallback or new onboarding algorithm is authorized
by a completion report. A separately specified owned onboarding path is still needed.

The legacy target-repair helper rejects owned or unresolved plans. Its caller now
performs that same check before Wger sync, preventing an unsupported repair from
creating fresh imports that invalidate otherwise eligible TMs. The helper repeats
the check after sync. This is a preflight only, not transactional owned repair.
Any future owned repair must prove current owned inputs and recheck exact workout
ownership and previous values in its write transaction. The existing legacy local
helper is not an owned repair path; null plans remain export-ineligible.

## Local workflow and migration

Upgrade with the authoritative runner to `20260909_scoped_strength_completion`.
The migration leaves old global unlock state unchanged and creates empty scoped
report/grant tables. It adds composite plan/week/workout keys and retention FKs;
reported prescriptions cannot be deleted or reparented. Previous SQL checksums
and the previous-release pointer are unchanged. No downgrade is supplied.

The trusted local CLI uses the same profile-management authority as connection
management. There is no new public API, browser submission, scheduled job or
message. Substitute reviewed positive IDs and an explicit actual performed date:

```bash
pete strength-completion review --profile-id 41 --workout-id 123 --status completed --performed-on 2026-09-08 --reason "Confirmed prescribed work with athlete" --output completion.json
pete strength-completion record completion.json
pete strength-completion reassess --profile-id 41
```

Review prints a request file without recording completion. Inspect the exact
prescription and identity before recording. The CLI refuses to overwrite a request
file. Keep it for exact retries. For a correction, run review again for that same
workout; the new file carries its expected current report. `not_completed` and
`unknown` omit `--performed-on`. Reports require active profile ownership and do
not require or establish a Wger connection. Evaluation/reassessment requires its
executable source and never fetches from the provider automatically.

Before reassessment, explicitly refresh the necessary source windows through the
existing bound ingestion workflow and review any changed completion prescriptions.
Reassessment replays the current chain's retained grant dates plus the current
profile-local cutoff. Failure rolls back the whole pointer/grant update. A
historical new selection earlier than the latest current grant is unavailable;
existing episode prescriptions still use their stable assignments. The source
lease precedes a source advisory lock and then the per-profile report lock;
report-only transactions use the profile lock. Distinct profiles can report
independently. Difficulty requires pool capacity for the source lease plus its
transaction, as existing assessment reads do.

The completion contract does not make Wger output, time/side semantics, identity
attestation or deployed behavior live-verified. No live account mutation or
production migration is part of this delivery.
