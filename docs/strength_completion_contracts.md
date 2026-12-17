# Reported strength completion and historical difficulty

[R4C](training_retirement_handoffs/R4C.md) keeps local reports and corrections
for retained workouts. JEFIT owns exercise selection and progression.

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

## Retained records

Migration `20260909_scoped_strength_completion` introduced scoped report and
grant tables with retention constraints. Keep the composite plan, week and
workout keys, original reports, corrections, past grants and current pointers.
Historical exercise eligibility and grant decisions can be inspected against
the [original contract](https://github.com/ricwheatley/Pete-Eebot/blob/1f51eb3e38e03ef18b0ffac8529c84b9a26dea7f/docs/strength_completion_contracts.md).

R4C removes difficulty reassessment and the grant writer. A completion or a
correction cannot change an exercise cap, template, target or training maximum.
A historical grant confers no authority to select or prescribe an exercise.
No backfill or grant replay is required.

## Local workflow

The trusted local CLI uses the same profile-management authority as connection
management. There is no new public API, browser submission, scheduled job or
message. Substitute reviewed positive IDs and an explicit actual performed date:

```bash
pete strength-completion review --profile-id 41 --workout-id 123 --status completed --performed-on 2026-09-08 --reason "Confirmed prescribed work with athlete" --output completion.json
pete strength-completion record completion.json
```

Review prints a request file without recording completion. Inspect the exact
prescription and identity before recording. The CLI refuses to overwrite a request
file. Keep it for exact retries. For a correction, run review again for that same
workout. The new file carries its expected current report. `not_completed` and
`unknown` omit `--performed-on`. Reports require active profile ownership.
They use a per-profile lock and work independently of a Wger connection.
Neither operation contacts a provider.
