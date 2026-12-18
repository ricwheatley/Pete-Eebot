# Native AI server runbook

**No server action while the feature is in draft.** After separate release
approval, leave AI disabled until ready to run these checks. The existing
service, scheduled jobs, ChatGPT integration and Telegram need no new key.

## Delivered through the existing pipeline

The normal GitHub main deployment installs the frozen wheel and Pillow,
runs schema preflight, takes a local backup, applies transactional revision
58 (`20261229_ai_usage`), verifies schema access, installs cron and restarts
`peteeebot.service`. Check the deployed SHA in Release checks, matching
schedule, zero pending migrations and a fresh backup. Check job history
separately. Rehearse a private restore with the new table. A successful
dump alone does not demonstrate recovery.

## Interactive, after deployment

On the server use Bash and an account with sudo. Run the following blocks
in one shell. These checks do not make AI requests.

```bash
cd /opt/myapp/current
pete_server_python() {
  sudo -u deploy env PETEEEBOT_ENV_FILE=/opt/myapp/shared/.env \
    /opt/myapp/shared/venv/bin/python -I "$@"
}
pete_ai_check() {
  sudo -u deploy env PETEEEBOT_ENV_FILE=/opt/myapp/shared/.env \
    PETEEEBOT_AI_CONFIG_FILE=/etc/pete-e/ai/policy.json \
    /opt/myapp/shared/venv/bin/python -I -m pete_e.cli.ai "$@"
}
systemctl is-active peteeebot.service
curl -fsS http://127.0.0.1:8000/healthz
curl -fsS http://127.0.0.1:8000/readyz
pete_server_python -m pete_e.cli.schema verify
pete_server_python -m pete_e.cli.ai status
pete_server_python - <<'PY'
from pete_e.infrastructure.postgres_dal import get_pool
with get_pool().connection() as conn:
    for privilege in ("SELECT", "INSERT", "UPDATE"):
        print(privilege, conn.execute(
            "SELECT has_table_privilege(current_user,'public.ai_usage',%s)", (privilege,)
        ).fetchone()[0])
    print("Active profile IDs", conn.execute(
        "SELECT id FROM user_profiles WHERE is_active ORDER BY id"
    ).fetchall())
PY
```

Expect live, healthy, compatible, disabled and all three privileges true.
If grants differ, follow [schema role guidance](schema_management.md#roles-and-privileges)
with the database owner. Verify your exact profile ID privately. Stop if
ownership is unclear. Never substitute the first available profile.

## Optional protected local configuration

AI1 has no web consumer. Scope the typed policy path to the operator
command above. No systemd edit, restart or shared `.env` change is needed.
The existing settings model rejects undeclared dotenv fields. Never put
an API key there. A required systemd LoadCredential on the primary unit
could prevent unrelated functions starting if the file disappeared.
A root-controlled directory and deploy-readable private files work for
both CLI and the future service. Processes running as deploy can read
the key. Protect this account, keep credentials outside Git and database
dumps and rotate separately after recovery.

Review project data controls, model support and current [pricing](https://openai.com/api/pricing/)
first. Restrict the project credential to the required Responses capability.
Use a model with fixed per-token pricing and strict JSON Schema support.
Use an explicit dated model version where possible. Set project alerts.
Do not enable models with unaccounted tools or pricing tiers.

Create a disabled policy. These first-install commands refuse to overwrite
an existing file. Rates are integer nano-USD per token. Multiply the USD
price per million by 1,000 and round up. Enter only an incremental cache
write premium, zero if none. Multiply each budget in USD by 1,000,000,000.
Use the full published model context as the input bound, including images.
A budget below one worst-case reservation safely blocks the probe.

```bash
read -rp 'Verified active profile ID: ' PROFILE
sudo install -d -o root -g deploy -m 0750 /etc/pete-e/ai
sudo python3 - "$PROFILE" <<'PY'
import json, os, pwd, sys
def ask(label):
    with open("/dev/tty") as tty:
        print(label, flush=True)
        return tty.readline().strip()
def number(label):
    return int(ask(label))
route = dict(model=ask("Model ID"), pricing_version=ask("Rate card version"),
    max_input_tokens=number("Full context tokens"), max_output_tokens=512,
    input_nusd=number("Input rate"), cached_nusd=number("Cached input rate"),
    cache_write_extra_nusd=number("Cache write premium"), output_nusd=number("Output rate"))
policy = dict(enabled=False, profiles=[int(sys.argv[1])], timeout_seconds=20,
    daily_nusd=number("Daily budget"), monthly_nusd=number("Monthly budget"),
    routes=dict(probe=route, nutrition=route))
user = pwd.getpwnam("deploy")
os.umask(0o077)
with open("/etc/pete-e/ai/policy.json","x") as out:
    json.dump(policy,out)
    out.flush()
    os.fchown(out.fileno(),user.pw_uid,user.pw_gid)
    os.fchmod(out.fileno(),0o600)
PY
pete_ai_check status
```

Expect disabled. If invalid, correct the non-secret policy before proceeding.
Provision through the hidden terminal prompt. Do not paste the credential
in a command, chat, ticket or shell variable.

```bash
sudo python3 - <<'PY'
import getpass, os, pwd
with open("/dev/tty","r") as tty:
    assert tty.isatty()
key = getpass.getpass("Restricted project credential: ")
assert key.isascii() and key.isprintable() and key and " " not in key
user = pwd.getpwnam("deploy")
os.umask(0o077)
with open("/etc/pete-e/ai/openai.key","x") as out:
    out.write(key)
    out.flush()
    os.fchown(out.fileno(),user.pw_uid,user.pw_gid)
    os.fchmod(out.fileno(),0o400)
PY
sudo stat -c '%U:%G %a %n' /etc/pete-e/ai/{policy.json,openai.key}
sudo -u deploy /opt/myapp/shared/venv/bin/python -I -c '
from pathlib import Path
from pete_e.domain.ai import Policy
p = Path("/etc/pete-e/ai/policy.json")
policy = Policy.model_validate_json(p.read_bytes())
p.write_text(policy.model_copy(update={"enabled":True}).model_dump_json())
'
pete_ai_check status
pete_ai_check usage --profile "$PROFILE"
```

Expect deploy:deploy 600 and 400 respectively. Configured means locally
readable only. The CLI should list probe and nutrition. The API process
still has no policy path.

## Controlled paid tests only when authorised

Each command below with the paid flag requests one synthetic result.
Run the probe first. Inspect the request ID, status and usage before
continuing. If delivery is uncertain, check the ledger and provider
dashboard before deciding about another request.

```bash
pete_ai_check probe --profile "$PROFILE" --allow-paid-request
pete_ai_check usage --profile "$PROFILE"
```

```bash
pete_ai_check estimate --profile "$PROFILE" --allow-paid-request
pete_ai_check usage --profile "$PROFILE"
```

Expect success and daily/monthly rows for the respective use case. This
tests a structured banana estimate through provider and ledger only.
No meal is saved. Full Food acceptance belongs to AI2 on a disposable
profile. Check a single accepted entry, replay the same event, verify one
receipt and one change in totals, amend the portion and check the revision
and profile-local totals again. Do not run against personal history.

## Disable and recover

```bash
sudo -u deploy /opt/myapp/shared/venv/bin/python -I -c '
import json
from pathlib import Path
p = Path("/etc/pete-e/ai/policy.json")
p.write_text(json.dumps(dict(json.loads(p.read_bytes()), enabled=False)))
'
pete_ai_check status
curl -fsS http://127.0.0.1:8000/readyz
```

Expect disabled and healthy. End any active probe and reconcile outstanding
holds. Revoke the key in the provider project if compromised. Keep the
revision 58 binary and ledger for a forward repair. A pre-58 binary will
reject the new schema. If full recovery is necessary, use the documented
[matched release and backup procedure](schema_management.md#transactions-failure-and-recovery)
and reconcile post-backup records before restoring access.

## AI2 Food activation

**Only after a separately approved AI2 release.** Revision 59
(`20261230_food`) adds `food_receipts`. Keep the preceding AI1 checks.
Check that Release checks reports the matching build, schema 59 (60 with AI2B) and zero
pending revisions. Verify private backups include both nutrition tables.
The Food tab works with no AI policy. Use a disposable assigned test
profile to check saved versions, one-tap logging, lost responses and
corrections before sending anything to a provider.

```bash
pete_server_python - <<'PY'
from pete_e.infrastructure.postgres_dal import get_pool
with get_pool().connection() as conn:
    for privilege in ("SELECT", "INSERT"):
        print(privilege, conn.execute(
            "SELECT has_table_privilege(current_user,'public.food_receipts',%s)", (privilege,)
        ).fetchone()[0])
PY
```

Both must be true. Use the AI1 provisioning and paid checks only when
authorised. The AI1 CLI policy leaves web estimation off by default.
To enable it interactively after the checks, verify the allowed profile
list first. Confirm the ingress supports the bounded upload size and
request timeout before using photos. Leave the camera permissions policy
in place. The page uses the operating system file picker.

```bash
pete_food_policy() {
  sudo -u deploy /opt/myapp/shared/venv/bin/python -I -c '
from pathlib import Path
import sys
from pete_e.domain.ai import Policy
p = Path("/etc/pete-e/ai/policy.json")
policy = Policy.model_validate_json(p.read_bytes())
assert sys.argv[1] in ("on", "off")
p.write_text(policy.model_copy(update={"native_food":sys.argv[1]=="on"}).model_dump_json())
' "$1"
}
pete_food_policy on
pete_ai_check status
sudo install -d -m 0755 /etc/systemd/system/peteeebot.service.d
sudo tee /etc/systemd/system/peteeebot.service.d/50-native-food.conf >/dev/null <<'UNIT'
[Service]
Environment=PETEEEBOT_AI_CONFIG_FILE=/etc/pete-e/ai/policy.json
UNIT
sudo systemctl daemon-reload
sudo systemctl restart peteeebot.service
systemctl is-active peteeebot.service
curl -fsS http://127.0.0.1:8000/readyz
```

### Test the photo connection without spending credits

On today's Food page, open **Photo upload help → Test upload** under the
diary. On an AI-enabled profile this sends two synthetic requests on the
normal authenticated estimate route. Each carries padding, the profile
scope and a fresh test ID. No photo, description, AI request, consumption
record or pending receipt is involved. The usual command rate limits and
audit trail apply.

Expect **Received by Pete** for 4 KiB and 224 KiB. The second check is
slightly larger than a typical maximum browser photo submission after JSON
encoding. Compare Wi-Fi with mobile data if necessary. Stop on failure and
record the time, size and displayed reason. Avoid sharing full logs,
headers, private details or images.

- Failure on the first check calls for checking sign-in, connectivity,
  proxy and application status before assuming a size limit.
- If only the larger check fails, investigate request buffering, limits
  and transfer interruptions along the actual route. A 413 indicates a
  size rejection. A 400 with zero response bytes alone cannot establish
  which component ended the upload or how many bytes it received.
- Passing both confirms the synthetic transfers only. It cannot verify
  camera conversion, recognition, quota, or persistence.
- After a lost photo response, verify the diary before logging anything
  again. An automatic check reads the original event ID without resending
  the image. An uncertain check leaves **Check receipt** available.

### AI2C photo acceptance

AI2C stays on revision 60. No new settings, credentials, dependencies or
service changes are required beyond the provisioning above. Without
explicit enablement the camera is hidden. Saved meals and adjustments
of existing photo receipts still work. A code rollback to AI2B keeps
the committed nutrition entries and their ordinary Edit controls.

Only after authorising a paid check on an isolated profile, check the
name on Food and record the current usage and totals. Tap **Take photo**
once for an identifiable meal. Keep people, documents and personal details
out of the shot. Accept the image in the phone's camera. Pete should show
an estimate without a caption, catalogue or second confirmation. Check one
receipt, portions, assumptions, macros, local date and one diary entry.
Reload, tap **½**, then **1**. Check the same entry and restored totals.
Check `pete_ai_check usage --profile "$PROFILE"` for one estimate across
these steps. If verification fails, use **Check receipt** before any
further action. Avoid personal data in diagnostics. Test library uploads
or descriptions separately only if additional paid calls are authorised.

To disable browser estimates, run `pete_food_policy off` and reload Food.
Wait for any in-flight request and reconcile its receipt. To remove the
service override as well, rename just the new drop-in and restart.

```bash
sudo mv /etc/systemd/system/peteeebot.service.d/50-native-food.conf \
  /etc/systemd/system/peteeebot.service.d/50-native-food.conf.disabled
sudo systemctl daemon-reload
sudo systemctl restart peteeebot.service
curl -fsS http://127.0.0.1:8000/readyz
```

Keep the deployed manifest for forward repairs. Never downgrade the
migration ledger or restore a meal table in isolation.

## AI2B checked products

No key, policy, service override, dependency or scheduled job is needed.
The normal approved pipeline installs the assets and applies revision 60
(`20261231_product_labels`). Keep all existing backup and readiness gates.
If migration and runtime roles differ, have the database owner grant only
SELECT and INSERT on `public.food_product_labels` to the application role.
After deployment, confirm the merged build in **Account → Release checks**,
matching revision 60, zero pending and a current backup. On the server use
the existing runtime helper from this guide.

```bash
curl -fsS http://127.0.0.1:8000/readyz
pete_server_python - <<'PY'
from pete_e.infrastructure.postgres_dal import get_pool
with get_pool().connection() as conn:
    for privilege in ("SELECT", "INSERT"):
        print(privilege, conn.execute(
            "SELECT has_table_privilege(current_user,'public.food_product_labels',%s)", (privilege,)
        ).fetchone()[0])
PY
```

Expect healthy readiness and two true values. Follow the
[phone check](native_ai_handoffs/AI2B.md#phone-check) on a disposable
profile. Include labels, receipts, profiles and nutrition logs together
in a private full-database restore rehearsal. On failure, pause Food
writes and fix forward with the current manifest. A UI revert must retain
the revision 60 reader, calculation and receipt logic to safely interpret
linked meals. Do not drop the table or reset migration history.

## AI3 Talk

After separate merge approval the existing pipeline applies revision 61
(`20270101_native_talk`). No new service, key, dependency or scheduled job
is required. Leave Talk off until you check the build, matching schedule,
current backup and zero pending migrations in Release checks. Include both
new tables in a private full restore rehearsal. Protect backups as private
conversation history, including content cleared after a backup was taken.

Use the Bash helpers above on the server. Expect healthy readiness,
compatible schema and all privileges true. If needed, ask the database
owner to grant just the missing privileges to the runtime role.

```bash
curl -fsS http://127.0.0.1:8000/readyz
pete_server_python -m pete_e.cli.schema verify
pete_server_python - <<'PY'
from pete_e.infrastructure.postgres_dal import get_pool
with get_pool().connection() as conn:
    for table in ("public.talk_turns", "public.talk_preferences"):
        actions = ["SELECT", "INSERT", "UPDATE"]
        if table.endswith("preferences"):
            actions.append("DELETE")
        for action in actions:
            print(table, action, conn.execute(
                "SELECT has_table_privilege(current_user,%s,%s)", (table,action)
            ).fetchone()[0])
PY
```

For activation, complete the protected AI1 setup and confirm AI2's
`50-native-food.conf` policy path. If absent, use just the systemd
installation and restart block above from `sudo install -d -m 0755`
onwards. Leave `native_food` off if you do not want meal estimation.
Talk and Food use the same approved profiles, budgets and project.
Check the profile list privately before enabling. The following helper
keeps any existing conversation route. Otherwise it copies the nutrition
model and rates. Only proceed if the model supports strict structured
output and its limits and current pricing are suitable for both uses.

```bash
pete_talk_policy() {
  sudo -u deploy /opt/myapp/shared/venv/bin/python -I -c '
import sys
from pathlib import Path
from pete_e.domain.ai import Policy, UseCase
p = Path("/etc/pete-e/ai/policy.json")
policy = Policy.model_validate_json(p.read_bytes())
if sys.argv[1] not in ("on", "off"):
    raise SystemExit("Specify on or off")
enabled = sys.argv[1] == "on"
routes = dict(policy.routes)
if enabled and UseCase.CONVERSATION not in routes:
    routes[UseCase.CONVERSATION] = routes[UseCase.NUTRITION]
updated = policy.model_copy(update={"native_talk": enabled, "routes": routes})
data = updated.model_dump_json()
Policy.model_validate_json(data)
p.write_text(data)
print("Talk enabled flag", Policy.model_validate_json(p.read_bytes()).native_talk)
' "$1"
}
sudo stat -c '%U:%G %a %n' /etc/pete-e/ai/{policy.json,openai.key}
pete_ai_check status
```

Expect deploy ownership, policy 600, key 400 and configured status.
On an approved test profile only, use the same verified PROFILE as above.

```bash
pete_talk_policy on
pete_ai_check status
pete_ai_check usage --profile "$PROFILE"
curl -fsS http://127.0.0.1:8000/readyz
```

Check for the conversation route. The web app reads the protected
policy on each request. When Food already uses this file, no restart,
new credential or systemd change is needed. Refresh **Account → AI usage**
and check **Pete on** and **Food AI on**. Open **Pete**, check the profile,
tap **How much protein today?** and compare with Food. This exact shortcut
runs locally. Reload
on a second signed-in device. After authorising one paid request, ask
“How much protein did I log yesterday?” Compare with Food and check
`pete_ai_check usage --profile "$PROFILE"` again. On a disposable profile
with a saved lunch, send “Log lunch” once then “I only ate half of that”.
Verify one revised entry, clear the thread and confirm the meal remains.
Use **Check reply** for uncertainty. Never resend to diagnose a timeout.

To roll back, run `pete_talk_policy off`, reload Talk and check readiness.
Reconcile in-flight requests in Food. The switch leaves earlier history
available to review and clear. Removing the shared policy path also
disables browser Food estimates. Keep the revision 61 manifest and fix
forward. Older policy readers may reject the new field. Never downgrade
the schema ledger or restore individual conversations into a live diary.

## AI4 Coaching

After separate merge approval the normal deployment applies revision
62 (`20270102_coaching_focus`) to `talk_preferences`. Existing settings
carry forward. AI3's policy, credential, privileges and service override
are sufficient. No new secret, model, dependency or job is needed.
Talk remains off by default. An already enabled profile gets the new
coaching replies and report buttons on upgrade.

Confirm the approved build, schema 62, zero pending migrations, schedule,
backup and job status in Release checks. With interactive access, run
the following using the helpers above.

```bash
systemctl is-active peteeebot.service
curl -fsS http://127.0.0.1:8000/readyz
pete_server_python -m pete_e.cli.schema verify
pete_server_python - <<'PY'
from pete_e.infrastructure.postgres_dal import get_pool
with get_pool().connection() as conn:
    print(conn.execute("""
        SELECT column_name, is_nullable FROM information_schema.columns
        WHERE table_schema='public' AND table_name='talk_preferences'
          AND column_name IN ('detail','focus') ORDER BY column_name
    """).fetchall())
PY
```

Expect healthy readiness, compatible schema and YES for both columns.
Rehearse restoring both settings with their owners in a private full
restore. Without a policy, confirm Talk remains off and Food works.
On an already enabled test profile, choose a focus in Talk → History.
Tap Morning report, then open a new conversation and tap a training
question and Explain that. Check the schedule, dates and evidence against
the source. Remove the focus from History on another signed-in device,
reload and check a new Weekly report. These shortcuts require no paid
AI request. Review usage with the AI3 helper. To disable Talk use
`pete_talk_policy off`, reload and verify readiness. Repair forward on
revision 62. The previous binary rejects a newer ledger.

## AI5 Mobile and usage

No new migration, package, credential, environment variable, systemd edit
or activation step. After a separately approved merge, the existing
pipeline installs the app. In Account → Release checks compare the running
build to the merge SHA. Check revision 62 (`20270102_coaching_focus`),
zero pending migrations, readiness, schedule, recent backup and jobs.

With interactive access, use the Bash helpers above. Expect an active
service, healthy readiness, compatible schema and an anonymous 303.
These commands make no provider calls.

```bash
systemctl is-active peteeebot.service
curl -fsS http://127.0.0.1:8000/readyz
pete_server_python -m pete_e.cli.schema verify
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8000/console/ai-usage
```

For an existing policy and the assigned numeric profile selected above,
compare the CLI with **Account → AI usage**.

```bash
pete_ai_check status
pete_ai_check usage --profile "$PROFILE"
```

Compare UTC windows and pricing versions. Divide nano-USD by one billion.
Known estimates exclude held amounts. Pending or uncertain charges still
consume the shared budget. Owners can compare available funds with the
reservation for each enabled route. Leave uncertain records intact and
investigate using request IDs. Reconcile against provider statements
separately, including credits. Refresh does not probe or spend.

### Interpreting budget holds

**Estimated spend** reflects reported usage. Each request first needs
enough budget for the configured maximum input and output. When usage
arrives Pete replaces that reservation with the estimate. If the cost
is unknown, **Budget holds** shows the latest ten such requests for
the active profile this UTC month. Today's holds are included in the
month. The shared limits apply across all authorised profiles.

For an unavailable response, match the request ID to the local
`AI provider unavailable` warning to check the HTTP status. Older builds
recorded only the outcome. Check provider usage separately. Never resend
an uncertain write or clear a hold based on the absence of a meal.
A valid AI response can still contain no identifiable food. Only a
matching Food receipt confirms a write.

### Phone acceptance

1. In Safari use Share → Add to Home Screen. Launch, sign in and check
   Today, Pete, Food, Plan, Trends and Account. Test portrait, landscape,
   the keyboard and VoiceOver. Shortcut support varies by browser.
2. Without a policy, expect AI off and existing manual and saved food
   controls available. Check the usage page with the assigned profile.
   In airplane mode on an already open page check the offline notice.
   Reconnect and verify there was no automatic submission. For interrupted
   sends check receipts or history before initiating any new request.
3. Only after separate authorisation for paid testing, follow the earlier
   probe, AI2C photo and AI3 Talk checks on a test profile. Check the camera
   and library including iPhone conversion. Verify each intended write in
   Food and inspect its AI activity separately. A saved meal or local
   report shortcut should incur no AI charge.

### Recovery and rollback

Rehearse a full private backup in an isolated, empty database with outbound
delivery and jobs disabled. Protect the dump and clone like production.
Check schema, assignments, catalogue versions, saved meals, receipts and
corrections, Talk history and preferences, cleared turns and budget holds
against the backup time. A backup can contain data deleted after that
time. Reconcile deletions and newer writes before any return to service.
Never point a rehearsal at the live database.

Only while still on schema 62 can the AI5 UI roll back to AI4.
For an AI incident with configured policies use the earlier
`pete_talk_policy off` and `pete_food_policy off` procedures and verify
readiness and disabled states. No database reversal is needed for AI5.

## Meal deletion and Undo after AI5

The approved pipeline installs revision 63 (`20270103_meal_visibility`).
No extra credentials, dependencies, grants or service changes are required
with the documented table privileges. Check **Account → Release checks**
in Owner view for the merge SHA, revision 63, zero pending, healthy
readiness, backup and matched schedule. Use the AI5 verification commands
above if working from the server.

On a disposable profile, log a saved meal. Select **Food → Edit → Delete meal**,
check the name, local date, time and calories and confirm once. Check the
meal count, totals and saved button, then **Undo**. Repeat after a reload
using **Deleted meals → Restore** on the meal's day. In an enabled
conversation, try “Delete my last meal”, check the preview, then Cancel.
These explicit commands need no provider request.

See [meal behaviour](native_ai_handoffs/AI2.md#meal-deletion-and-undo).
If a problem occurs after migration, restrict writes and repair forward on
revision 63. Do not revert to a reader that counts deleted entries. Rehearse
recovery privately and reconcile later deletions before returning a backup
to service.

## Brew and manual measurements

The approved deployment installs revision 64 (`20270104_body_measurements`).
No new dependencies, secrets, AI settings or scheduled jobs are needed.
The runtime needs SELECT and INSERT on the new table. Verify the running
build, schema 64, zero pending, healthy readiness, matched schedule and a
recent private backup in **Account → Release checks**. Repair forward on
this schema. See [schema management](schema_management.md) for restore checks.

Use a disposable profile to check the following in User view.

- **Food → Quick log → Log a brew** records a single cup using the generic
  semi-skimmed milk estimate (89 ml at 49 kcal per 100 ml, approximately
  44 kcal). Tea or coffee contributes no allowance for sugar or other extras.
  Edit or delete the diary entry as usual. No AI request is made.
- **Trends → Body measurements** accepts partial tape readings in cm.
  Choose the date before filling in the form. Save, reopen from history,
  correct a reading and verify one current entry for that date.
- For callipers enter all three right-side skinfolds in mm. The men's
  equation uses chest, abdomen and thigh (Jackson & Pollock, 1978).
  The women's uses triceps, suprailiac and thigh (Jackson, Pollock & Ward,
  1980). Pete uses completed years on that date from the profile or asks
  for age if missing. With age 40 and 12, 20 and 16 mm respectively,
  expect 15.6% for men and 20.7% for women after the Siri conversion.
  Estimates beyond the study age ranges carry a warning. These readings
  are separate from Withings, Apple Health and coaching. Corrections retain
  prior revisions in PostgreSQL. The latest equation for that profile up to
  the selected date is offered next time.
