In ricwheatley/Pete-Eebot, guide the operator one step at a time through
the prepared J06L trial update. Inspect Git status, HEAD, origin and
applicable AGENTS.md. Fetch delivery/J06L-compat and main. Verify origin,
sole parent b1a14880f2f1d852b08aaf24db95d3648e6fcc97, prompt-only diff
at docs/jefit_handoffs/next_prompt.md and exact text. Stop on mismatch.
Check later main changes. Preserve unrelated work.

Read docs/jefit_delivery_plan.md, handoff index, J06 through J06L including
the compatibility update, operator runbook and contracts. Dates agreed.
Verify original unused checkout and fetched SHA before switching. Use
bash scripts/jefit_trial.sh update and confirm zero reservations, no receipt
and unused admission. Never repeat prepare. If already attempted, stop
and review sanitized status only.

Only the operator invokes run after confirming private controls, budget
and read-only PAT locally. Three GETs maximum, no retries. Never request
secrets or payloads. No edits, automatic trial, sync, messages, schedule
changes, deployment, migration, merge, activation or J07. Keep Wger and
rollback barriers. Report passed, failed and unrun checks.
