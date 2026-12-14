# JEFIT handoffs

The [delivery plan](../jefit_delivery_plan.md) owns status, dependencies and
acceptance. Start from the [current prompt](next_prompt.md). The prior
[refactor records](../refactor_handoffs/README.md) remain historical.

| ID | Record |
| --- | --- |
| Planning | [Plan baseline](planning.md) |
| J01 | [Offline REST characterization](J01.md) · complete |
| J02 | [Read-only connection](J02.md) · complete offline |
| J03 | [Workout evidence and revisions](J03.md) · complete offline |
| J04 | [Import, backfill and reconciliation](J04.md) · complete offline |
| J05 | [Scoped history and observed context](J05.md) · complete offline |
| J06 | [Source switch and populated recovery](J06.md) · complete offline on delivery/J06-continuation |
| J06V | [Operator verification follow-up](J06V.md) · complete offline |
| J06T | [Trial preparation](J06T.md) · complete offline |
| J06L | [Operator trial runner](J06L.md) · complete, operator agreed and admission closed |
| J06A | [Production integration readiness](J06A.md) · complete offline |
| J06B | [Production integration](J06B.md) · complete offline |
| J06C | [Shadow-read hardening](J06C.md) · operator shadow comparison complete |
| J06D | [Daily saved activity](J06D.md) · complete offline |

Next is a separate shadow-read decision. Preserve the closed trial ledger.
J07 is blocked pending verified
cutover and a reviewed rollback window. No production activation.

Add one linked `<ID>.md` here and in the register at closeout. Append dated
updates on continuation. Keep earlier decisions and explain superseding ones.
Use the [refactor record template](../refactor_handoffs/README.md) with the
JEFIT paths and [two-commit protocol](../jefit_delivery_plan.md#closing-a-delivery-chat).
Include date, status, starting SHA, prerequisites, outcome, decisions, evidence
per criterion, exact commands and results, failures, unrun checks, migrations,
rollback, outstanding risks and next ID. Separate synthetic, database and
authorized live evidence. Never include secrets or private workout data.
Resolve the record commit with `git log -1 --format=%H -- docs/jefit_handoffs/<ID>.md`.
