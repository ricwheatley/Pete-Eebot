# Refactor handoff records

The [working delivery plan](../refactor_delivery_plan.md) owns status, order and
acceptance criteria. [next_prompt.md](next_prompt.md) is the current copyable opening
prompt; overwrite it at each closeout and use Git history for earlier versions.

| Deliverable | Status | Record |
| --- | --- | --- |
| 12: Close exposed reads and define authority contracts | complete | [12.md](12.md) |
| W01: Characterize Wger payload and outcome behaviour | complete | [W01.md](W01.md) |
| W02: Exercise performance metadata and validation | complete | [W02.md](W02.md) |
| 13a: Profile-owned connections and ingestion sources | complete | [13a.md](13a.md) |
| 13b: Connection-owned Wger export and replacement | complete | [13b.md](13b.md) |
| 14: Profile-owned Wger evidence and assessment inputs | complete | [14.md](14.md) |
| 15: Scoped derived training facts and legacy TM policy | complete | [15.md](15.md) |
| 16: Explicit-profile jobs, delivery and coordination | complete | [16.md](16.md) |
| 17a: Versioned coaching context | complete | [17a.md](17a.md) |
| 17b: Prescription propagation and coordinator evidence wiring | complete | [17b.md](17b.md) |
| 18: Retire compatibility decision paths | complete | [18.md](18.md) |
| W03: Profile equipment and achievable loads | complete | [W03.md](W03.md) |
| W04: Laterality, duration and body-weight semantics | complete | [W04.md](W04.md) |
| W05: Profile rest policies | complete | [W05.md](W05.md) |
| W06: Integrated PostgreSQL and Wger contracts | complete | [W06.md](W06.md) |

The register ends here. [The current prompt](next_prompt.md) proposes a
separate decision if requested. No further work is approved. Carry forward
[snapshot v1](../plan_generation_context.md), the [command contract](../profile_command_contracts.md), the dated 15 completion
and its owned onboarding and repair limits. No additional Wger execution
or provider deployment is authorized.

Create one record per deliverable as `<ID>.md` (for example `12.md`, `13a.md`, or
`W01.md`) and link it from the plan's register and an index here, replacing the
initial no-records statement above. If resuming a partial deliverable,
append a dated update rather than erasing its earlier evidence. If a completed
decision changes later, explain that in the new deliverable's record and update
the working plan rather than rewriting historical results as if they were always
true.

Use this template, scaled to the work. Include exact commands and observed results;
do not copy the prior review's test counts as fresh verification.

```markdown
# <ID>: <deliverable title>

Date:
Status: planned | in_progress | blocked | complete
Starting commit:
Prerequisite records:

## Outcome

Concrete behaviour before and after, with links to the relevant implementation.

## Accepted decisions

Ownership, compatibility, schema, algorithm or rollout decisions, and why.
Distinguish settled decisions from questions the next deliverable must resolve.

## Acceptance evidence

| Criterion | Result | Evidence |
| --- | --- | --- |
| ... | met / unmet / not applicable with reason | Test, code or documented result |

## Verification

| Command or check | Observed result | Limits |
| --- | --- | --- |
| ... | ... | Mocked boundary, disposable PostgreSQL, or live provider, as applicable |

Required checks not run, failures and blockers must be explicit.

## Migration and operation

Schema changes, retained data, rollout gates, configuration changes and rollback.
State whether deployment or live-provider verification actually occurred.

## Remaining work and risks

Concrete follow-ups with owning deliverable IDs; no implicit completion claims.

## Next delivery

Recommended ID and why its prerequisites are satisfied, or why this deliverable
must continue. List relevant files and decisions the next prompt must carry.
Note changes to the working plan's scope or order.

## Commit reference

This record is included in the deliverable commit. Resolve it with:
git log -1 --format="%h %s" -- docs/refactor_handoffs/<ID>.md

If implementation was committed separately, list those existing hashes here.
```

Follow the [delivery protocol](../refactor_delivery_plan.md#closing-a-delivery-chat).
Commit the deliverable and record first. Pin that commit in the next prompt,
then commit the prompt separately on the same branch. Push the delivery
branch and verify its remote tip before reporting a fresh-chat handoff.
Return the full checked-in prompt. A merge or deployment is unnecessary.
