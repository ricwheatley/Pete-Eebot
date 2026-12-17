# AI4 · Pete's coaching in Talk

Branch `feature/native-coaching` starts from GitHub main `025236c7` after
#212. R5 remains independent. See the [release checklist](../native_ai_server.md#ai4-coaching).

## Decisions

- `10ceedc` extends the existing account and profile preference row in
  revision 62. The only new durable memory is an optional report focus.
  Select running distance, recorded strength sets, protein or sleep in
  **Talk → History → Coaching focus**. Select **No saved focus** to
  remove it. Clearing a thread preserves settings. Removing a setting
  does not rewrite answers already in history or retained backups.
  Changing focus never changes goals, limits, schedules or prescriptions.
- `73b8de4` consolidates native identity, interpretation instructions and
  safety language in `application/pete_voice.py`. Keep the existing
  [JEFIT authority](../pete-coach/01_Custom_GPT_Decision_Engine_Instructions.md#jefit-authority)
  and plain, supportive British voice. The Custom GPT, MCP, Ollama,
  Telegram and scheduled reports retain their channel-specific contracts.
  Never import personal example targets from those instructions.
- `9427e09` adds one-tap morning and weekly reads and **Explain that**.
  The local follow-up reads the same subject and period again from the
  authorised profile. It requires the preceding answer to be relevant
  and from today in the profile's zone. Changed evidence may change the
  answer. The old answer remains a snapshot.

## Authority and limits

Use the existing `coach_reports` snapshots, `MetricsService` readiness and
`coach_quality` run advice. Observed sleep and heart readings carry dates.
Explain the calculated comparison with the 28-day baseline, including
missing data. A green recovery rating can coexist with advice to ease off
after a jump in running load. Active restrictions and current check-ins
take precedence. A scheduled session is never medical clearance.

The dated JEFIT calendar owns the four-week programme. Show recorded
moves and approved replacement names, omit original targets, and label
future sessions provisional. Withhold stale prescriptions. Only explicit
rest is rest. Never infer a reason for a change or recommend a deload.
Compare the latest dated benchmark with a strictly earlier one of the
same metric and unit. Avoid race predictions or progress claims based
only on distance. A report focus highlights recorded observations from
the same snapshot, including gaps.

The conversation model still returns only validated intent fields.
No extra provider request, arbitrary prose, stored preference, report or
previous message body is needed for these explanations. A current typed
question may itself contain sensitive information. A local check for
specific warning phrases precedes Food commands and model calls. The
classifier can also signal concern. A safety reply in the last six turns
of the same thread blocks further readiness and training advice. This
heuristic can miss paraphrases or overreact to a negated symptom. It
cannot diagnose, provide clearance or enforce a clinical restriction
across conversations. No inferred medical memory is created.

## Evidence and continuation

`tests/application/test_native_coaching.py` uses the synthetic report
fixtures shared with the ChatGPT examples. PostgreSQL tests cover
upgrading a revision 61 preference, isolation, resets, safety and reads
through the real browser boundary. Local headless Chromium exercises
covered 320–1280 px layouts, focus changes and removal, one-tap reports,
explanations, lost replies, photo modes and Food regressions. Provider
tests use fakes. Live output, provider cost, iPhone behaviour, deployment
and private recovery still need separate acceptance.

After review and merge, start AI5 on a dedicated branch from updated
GitHub main. Review installed mobile navigation and accessibility, add
profile-scoped usage and cost views from the existing ledger, and
exercise recovery and operational controls without paid calls.
