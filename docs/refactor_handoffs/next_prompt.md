# Opening prompt: deliverable 12

Implement deliverable **12: Close exposed reads and define authority contracts**
from `docs/refactor_delivery_plan.md` in this repository.

Read applicable AGENTS.md instructions, the full working delivery plan, and
`docs/refactor_handoffs/README.md` first. Inspect the current Git state and code;
the reviewed baseline was `ea33ac3`, and this is the first implementation
deliverable in the new plan. Preserve unrelated work. Treat this as an
implementation request, not another planning-only review.

Complete this bounded scope:

1. Make `/recent_workouts` use an explicitly authenticated principal and resolved
   authorized profile at the application boundary. Reuse established structured
   running ownership and legacy-access rules. Cover direct application calls as
   well as HTTP calls, including missing/unassigned-profile behaviour.
2. Prevent that profile-facing response from exposing global strength history.
   The current `_recent_workouts_for_profile` helper still joins global strength,
   so merely calling it is insufficient. Until scoped strength arrives in 14/15,
   represent strength as explicitly unavailable while preserving useful response
   compatibility. Do not implement Wger evidence ownership in this deliverable.
3. Give any retained unrestricted diagnostic an explicit global-read authority or
   keep it trusted/local-only. Assignment-scoped operators must not gain global
   profile access merely because they have the operator role.
4. Audit command-target authorization and other global report consumers. In
   particular, `/run_pete_plan_async` currently checks operator role but enqueues
   a CLI command without authorizing a profile target. Close immediate unauthorized
   access under an explicit policy, record residuals with owning deliverable IDs,
   and leave the full durable profile-job implementation to 16.
5. Record the initial authority, legacy-access, connection-identity and staged
   rollout contracts required by the plan. Mark unresolved product choices
   explicitly; do not invent historical ownership or silently weaken acceptance.
6. Correct stale descriptions in the multi-profile migration note, unified planner
   reference and strength episode documentation. Health and structured running
   have scoped paths; global strength remains transitional. The coordinator
   already runs, while its evidence assembler is unwired. Its prescription
   propagation issue belongs to 17b unless a separately recorded scope change is
   justified by a dependency.

Start with `pete_e/api_routes/metrics.py`, `dependencies.py`, `plan.py`,
`pete_e/application/api_services.py`, `profile_service.py`, the profile running
reader, and the corresponding authorization/API/application tests. Search for all
callers and check actual code rather than relying on old line numbers.

Run meaningful checks according to `docs/testing.md`, including authenticated
route contracts and application-boundary tests for authorized/default/unassigned
profiles, absence of global running/strength fallback, and the chosen command
policy. Add PostgreSQL integration verification if the implementation changes
persistence behaviour. State which checks actually ran and any limits. Do not
change coaching algorithms, introduce multi-account Wger execution, or mutate
live provider accounts as part of verification.

Before closing, review the diff, update the working plan's status and decisions,
and write `docs/refactor_handoffs/12.md` with acceptance evidence, exact test
results, unresolved risks and prerequisite conclusions. Rewrite
`docs/refactor_handoffs/next_prompt.md` with a context-aware opening prompt for
**W01: Characterize Wger payload and outcome behaviour**, the next planned
deliverable. If 12 is incomplete, leave a continuation prompt for 12 instead.

Commit the task-owned code, tests, documentation and handoff locally. Do not push
or deploy. In the final response, confirm the outcome, verification and limits,
and commit hash. End with the exact copyable next prompt matching the checked-in
file. Stop after this deliverable; the next prompt will be used in a new chat.

Recommended model: GPT-6 Astra, High reasoning. This is guidance, not a requirement
to change the current session's model or delegate to other agents.
