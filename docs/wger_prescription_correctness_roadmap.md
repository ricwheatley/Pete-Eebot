> Historical design record. For current strength sources and operations, see [JEFIT operations](jefit_read_operator.md).

# Wger Prescription-Correctness Roadmap

Delivery IDs W01-W06, status, integration dependencies and chat handoffs are
tracked in the [working refactor delivery plan](refactor_delivery_plan.md). The
requirements below remain the product specification for those deliverables.

W01 is complete: [payload and outcome contracts](wger_payload_outcome_contracts.md)
record the supported local API v2 / 2.5.0 schema baseline, pinned upstream 2.5
evidence, synthetic contracts and unverified deployed behavior. W02 is complete:
[performance contracts](exercise_performance_contracts.md) define UUID catalog
rules, canonical target validation and transient omission evidence. The core sequence through [18](compatibility_retirement.md) is complete locally. [W03 equipment](profile_equipment.md) is complete locally.
[W04 performance semantics](refactor_handoffs/W04.md) complete section B
locally for reviewed UUID rules. Existing plans keep their repetition shape.
Time requires an explicit unit conversion. Distance remains unsupported.
Only a matching owned export can identify a prescribed side. Keep the
single-account gate and [scoped strength availability](scoped_strength_facts.md).
[W05 rest policies](profile_rest.md) complete section C locally. [W06](refactor_handoffs/W06.md)
completes the local integration gate. See the [test inventory](testing.md#w06-integrated-coverage)
for what was exercised. Actual account identity, deployed API acceptance,
computed routines, rounding, timers and client logging remain unverified.
All production metadata seeds are explicitly unknown until reviewed by UUID.

The following requirements describe the completed local scope.

## A. Equipment and achievable-load modelling

Introduce a profile-owned equipment inventory capable of describing:

- bars and their empty weight;
- available plate denominations and quantities;
- whether plates must be loaded symmetrically;
- fixed-weight dumbbells or kettlebells;
- adjustable dumbbell increments;
- machine or cable-stack increments where relevant;
- exercises that use body weight or no external load.

Every weighted prescription must be normalized or rejected against the
applicable equipment before it reaches Wger. Load selection must be
deterministic and configurable or explicitly documented, including tie-breaking
and whether the result rounds nearest, down, or up.

Acceptance example: a 20 kg bar with 1.25 kg as the smallest plate cannot
produce a 33 kg deadlift. The system must select an achievable result such as
32.5 kg or 35 kg according to policy; it must never send the impossible 33 kg
prescription to Wger. The original calculated target and final exported target
must remain auditable. Not every exercise uses a standard barbell formula.

## B. Exercise performance semantics and laterality

Add explicit exercise rules/attributes instead of inferring behavior from an
exercise name. Model:

- weighted repetitions;
- body-weight repetitions;
- duration holds, stored canonically in seconds;
- weighted holds;
- time-based activity;
- unilateral/per-side performance;
- bilateral performance;
- alternating-side performance where needed;
- whether entered repetitions are per side or total.

Inspect Wger's supported workout and logging representation before choosing the
export shape. Define the relationship between local exercise metadata and Wger
exercise IDs without display-name matching.

Acceptance cases include separately loggable left- and right-side single-arm
dumbbell rows that retain sets, repetitions, and achievable load without
double-counting volume already expressed per side. A 30- or 60-second plank
must be stored, displayed, and exported as a timed hold, not kilograms and
repetitions. Body-weight and timed exercises must not be forced through a
positive-external-weight rule, while conventional weighted-repetition
exercises remain compatible.

## C. Configurable rest policy by exercise group

Replace hard-coded or week-only rest selection with profile configuration for:

- warm-up;
- main lift;
- assistance;
- core;
- mobility or conditioning where applicable.

Warm-up sets must not automatically inherit a main-lift rest such as 165
seconds. Define and test this precedence:

1. exercise-specific override, if supported;
2. profile exercise-group setting;
3. application default preserving current behavior.

Use the same resolved rest value in local plan output, previews, persisted
prescriptions, and Wger export. Use consistent user-facing naming, including
the spelling “assistance”.

## Recommended delivery sequence

See the delivery register for completed stages and outstanding verification.

1. Characterize current Wger exercise, set, logging, and rest payload behavior.
2. Introduce exercise performance metadata and validation without changing
   provider output.
3. Add profile-owned equipment inventory and achievable-load calculation.
4. Map laterality, repetitions, duration, body weight, and weighted holds into
   Wger's supported representation.
5. Add profile-owned rest-policy settings and use them during plan generation
   and export.
6. Add end-to-end PostgreSQL and Wger contract coverage.
