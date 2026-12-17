# AI3 · Talk to Pete

Branch `feature/native-talk` starts at GitHub main `fec0ab78` after #211.
Keep Food photo-first. R5 remains independent. See the
[server checklist](../native_ai_server.md#ai3-talk) before enabling.

## Decisions and delivery

- `48c3ddc` adds revision 61. Conversation access requires both the active
  profile and the signed-in account. History follows that pairing across
  devices. PostgreSQL holds message content, replies and one optional reply
  preference. Threads show 40 turns at a time. Confirmed Clear removes text,
  answers and request hashes from the active history. Replay protection
  retains IDs, ownership, order and timestamps. Previously made backups
  can still contain messages. Reset the preference separately in History.
- `37689f8` adds a browser-only read path to the existing coaching report
  builder. The four quick questions run locally once Talk is enabled.
  Other questions use the budgeted conversation route with strict
  topic, focus, period and detail fields. The provider gets today's local
  date, the current question and up to six recent topic descriptors in
  this thread. That question can itself contain sensitive information.
  Pete retrieves fresh evidence locally and renders the answer. Existing
  ChatGPT permissions, Telegram and the JEFIT four-week cycle stay intact.
- `d822ee1` adds the mobile Talk tab for operators and owners, reusing
  the Food photo preparation code. Browser requests carry CSRF protection,
  a profile/account scope, a thread version and an event ID. The browser
  keeps a pending ID in session storage. A second device with stale state
  must reload. An unfinished turn blocks new turns for up to three minutes.
  **Check reply** looks up the result or reconciles a committed Food
  receipt. It never sends another estimate or repeats the meal write.
- `bc0ad76` adds conservative ingredient substitutions, session checks
  during recovery and dated comparisons. Missing evidence stays visible.
  JEFIT controls its programme. Talk cannot change a routine, infer a
  deload, establish race readiness or invent a reason for a plan change.

## Supported conversation

Ask about current readiness, sleep, heart metrics, the morning or weekly
report, the dated JEFIT plan, recent workouts, goals, the last two completed
weeks, saved meals or today's and yesterday's diary. Try “How much protein
today?” then “And yesterday?”. The model can select only a read. Free-form
coaching prose, general historical search, inferred memories and long-term
summaries remain outside this increment.

Only a direct command in the current message or an explicit photo action
can change Food. “Log my saved breakfast” and “Log lunch” use the current
saved version locally. “Log a banana and a coffee” and **Log photo** use
Food estimation. **Estimate only** uses the photo library and leaves
the diary alone. Photos are transient. Receipt details in Talk reflect
the action at that time. Review the current revision in Food.

Try “I only ate half of that”, “That was 30g of butter, not 20g” or
“That was actually chicken rather than pork” immediately after a receipt.
The receipt must still match today's entry and revision, be the last
turn in this conversation and be under 30 minutes old. Ingredient changes
require a unique match. Substitution estimates just the new food per 100 g
and keeps the original grams. It cannot replace a verified label.
Ambiguous, stale and unsupported corrections go to Food for review.

## Verification and next work

Use the repository unit and contract suite, the disposable PostgreSQL
suite (especially `test_talk_store.py` and `test_talk_integration.py`),
installed wheel and ChatGPT worker checks. Synthetic browser exercises
covered 320–1280 px layouts, interrupted replies, both photo actions,
history, preference changes, corrections, deletion and Food regressions.
These checks use fakes. A real iPhone, provider behaviour, pricing,
deployment and restore still need separate verification.

Next prompt after review and release approval — start AI4 from the latest
GitHub main on a dedicated branch. Consolidate Pete's behavioural guidance
and test grounded explanations against existing decision, safety and
freshness fixtures. Keep JEFIT authoritative and make any new memory
reviewable, removable and separate from application records.
