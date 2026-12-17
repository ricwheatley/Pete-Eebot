# Training retirement handoffs

**Start here on mobile** · [Copy the next prompt](next_prompt.md) · [Delivery plan](../training_programming_retirement.md)

[R0](R0.md) implementation is complete. Review the [inventory](R0_inventory.md) and [phone checks](R0_release.md).
[Audit #198](https://github.com/ricwheatley/Pete-Eebot/pull/198) merged at `f53cf9b`. The owner reviewed Release checks after #199.
The earlier JEFIT handoffs describe provider integration and remain historical.

| Sprint | Outcome | Status |
| --- | --- | --- |
| [R0](R0.md) | Trace dependencies and establish remote checks | [Owner checks #199](https://github.com/ricwheatley/Pete-Eebot/pull/199) merged at `0a03e9cf`, owner checks matched except failed jobs under review |
| [R1](R1.md) | All live training views use dated JEFIT evidence after cutover | [#200](https://github.com/ricwheatley/Pete-Eebot/pull/200) merged at `750e2447` · phone checks pending |
| [R2](R2.md) | Retire commands, scheduling and active-plan coupling | [#201](https://github.com/ricwheatley/Pete-Eebot/pull/201) merged at `f6c42b1e` · phone checks pending |
| [R3](R3.md) | Deactivate legacy state while retaining history | [#202](https://github.com/ricwheatley/Pete-Eebot/pull/202) merged at `b7622a20` · verify revision 57 and counts |
| [R4A](R4A.md) | Remove strength programme orchestration | [#203](https://github.com/ricwheatley/Pete-Eebot/pull/203) merged at `eec529e2` · phone checks pending |
| [R4B](R4B.md) | Remove routine generation and automatic adjustments | [#204](https://github.com/ricwheatley/Pete-Eebot/pull/204) merged at `1f51eb3e` · phone checks pending |
| [R4C](R4C.md) | Remove unused wiring, flags and controls | [#205](https://github.com/ricwheatley/Pete-Eebot/pull/205) merged at `d070d7b0` · deployed and healthy |
| [R5](R5.md) | Verify production and [retained history](R5_inventory.md) | [Draft #206](https://github.com/ricwheatley/Pete-Eebot/pull/206) · live scheduled observations pending |

The [R5 record](R5.md) is the current production baseline. Earlier rows
describe checks at each release. A later successful install cannot establish
the outcome of an earlier deployment or delivery.

## Close each work session

Update the relevant sprint file and this table. Add a linked file for each new
sprint as work begins. Keep the next prompt short enough to paste on a phone.
If an existing PR is still open, give the next session its branch and remaining
work. If it merged, confirm the merge commit from GitHub before moving on.

| Evidence | Record |
| --- | --- |
| Change | Sprint, branch, PR, tested commit and behaviour |
| Tests | Commands, results, CI links and untested cases |
| Release | Merge SHA, running revision if known, backup and readiness evidence |
| Verification | Remote observations, pending scheduled events and access gaps |
| Recovery | Revert or repair procedure and any irreversible effects |
| Next | Smallest unfinished task and any decision the owner needs to make |

Do not mark deployment verified from GitHub CI or Pages alone. Summarise
private evidence without copying personal data, raw notifications or secrets.
