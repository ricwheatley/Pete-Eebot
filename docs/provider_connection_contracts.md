> Historical design record. For current strength sources and operations, see [JEFIT operations](jefit_read_operator.md).

# Profile-owned provider connections (13a/13b/14)

15 now supplies [explicit reported completion and scoped difficulty](strength_completion_contracts.md).
Operator reports establish exact owned prescription completion; Wger observations
remain separate performance evidence. No provider/export mapping supplies completion
authority, no historical row is attributed, and all existing rollout gates remain.

[15's derived-fact contract](scoped_strength_facts.md) now scopes operational
strength readers and TM eligibility. Additional Wger accounts remain disabled;
disconnection/default changes cannot release the immutable execution slot.
Profile workout reporting can return eligible source-owned repetitions with
explicit availability. This does not verify live identity or activate accounts.

The [delivery plan](refactor_delivery_plan.md) owns sequence and activation gates.
13a supplies durable selection and source lifecycle.
[13b supplies connection-owned exports](wger_export_contracts.md);
[14 supplies owned evidence and assessment inputs](wger_evidence_contracts.md). [12's authority restrictions](profile_authority_contracts.md),
[W01's provider baseline](wger_payload_outcome_contracts.md) and
[W02's performance contracts](exercise_performance_contracts.md) remain in force.

## Identity and cardinality

`provider_connections` reserves an immutable connection UUID, persisted profile
ID, provider identity, source configuration and timezone. Credentials are separate
protected files. The UUID is deterministically generated from provider, canonical
server URL and account ID during the explicit configured-source transition;
it is neither a credential hash nor authorization. `ProviderConnection.identity()`
is the exact envelope checked when credentials are loaded.

Supported cardinality is **one lifetime connection per provider per profile**.
A provider account cannot belong to two profiles, including after disconnect.
Dropbox has one immutable pair of HealthAutoExport folders per account/profile;
its namespace is also reserved to one connection. Multiple independent Withings
or Dropbox accounts can target different profiles. Combining accounts or folder
pairs within a profile, account transfers, source sharing, source replacement,
folder moves/replacements and profile reparenting are unsupported. They require
a separately reviewed migration/product change, not an update of this registry.
This conservative limit fits the existing health uniqueness keys; it does not
pretend those tables already distinguish multiple same-provider sources per owner.

The database enforces account/profile cardinality, provider shape, the retained
legacy slot, Dropbox namespace uniqueness, and checkpoint-provider foreign keys.
A trigger rejects changing identity fields or deleting a binding. Profile deletion
is restricted. Disconnect only changes `connected`; it never releases uniqueness.
Application registration also rejects a different installation UUID at an already
registered Wger server URL. All registration uses a shared database advisory lock.

| Provider | Authoritative/attested identity and discovery | Limits |
| --- | --- | --- |
| Withings | `userid` from an explicitly obtained OAuth token response, retained in the credential file and checked again on every refresh response | A pre-existing refresh-token-only file/env variable cannot identify a person. Obtain a new OAuth response before binding; do not infer from measurements or the current default. The operator supplies the authentic OAuth response; importing a JSON file is not a live verification. |
| Dropbox | SDK `users_get_current_account()` account ID and root namespace; `files_get_metadata()` immutable IDs for both configured folders | Uses the explicit namespace through `PathRoot.root`. Paths are normalized and pinned alongside IDs. Shared folders are rejected; changed/missing folder IDs or newly shared folders fail before ingestion. This is Dropbox HealthAutoExport, not Apple OAuth. |
| Wger | Operator-attested numeric account ID, operator-assigned installation UUID, and canonical API-root URL | The checked-in 2.5.0 `Userprofile` schema supplies no immutable account ID. Names, email, dates, translations, public routines and visibility cannot supply it. No automated account discovery or live credential/account verification is claimed. Rotation requires the same attested identity fields. Replacing/restoring an installation or changing its URL requires provenance review; integer IDs are not portable. |

Withings documents `userid` in its [OAuth response](https://developer.withings.com/developer-guide/v3/integration-guide/public-health-data-api/get-access/access-and-refresh-tokens-no-recover/).
Dropbox documents [account IDs](https://www.dropbox.com/developers/reference/migration-guide)
and [namespace rooting](https://developers.dropbox.com/en-us/dbx-team-files-guide).
These public references were consulted on 2026-09-07; no configured provider was
contacted during implementation. Wger remains API v2 / checked-in 2.5.0 / pinned
upstream 2.5, with deployed release and computed behavior unverified.

## Explicit transition and operator commands

Upgrade with the [authoritative migration runner](schema_management.md). Migration
and startup create **no bindings**, copy no credentials, and adopt no historical
records or global Apple checkpoints. Choose an existing active persisted profile
ID explicitly; a settings-only/null profile cannot own a connection. The trusted
local CLI has profile-management authority. Application lifecycle/ingest methods
require an explicit owner or `profiles:manage:any` principal; ordinary assigned
operators/readers cannot bind, rotate, disconnect or invoke this new manual lane.
There is no new browser/API connection-management endpoint. Existing exposed
global command/report gates are unchanged.

Prepare the configured credentials for the intended account, then run, replacing
the example profile, account, installation UUID and cutoff with reviewed values:

```bash
pete connections bind-configured withings --profile-id 1 --timezone UTC --legacy-default
pete connections bind-configured dropbox --profile-id 1 --timezone Europe/London --start-after 2026-09-07T00:00:00+00:00 --legacy-default
pete connections bind-configured wger --profile-id 1 --timezone Europe/London --account-id 123 --installation-id 00000000-0000-4000-8000-000000000001 --legacy-default
```

`--legacy-default` means the **durably reserved existing configured-source slot**
used by current scheduled/CLI callers. It is unrelated to `user_profiles.is_default`.
It is unique per provider and immutable, including while disconnected. Use this
only for the existing configured source, not to activate a new Wger account.
Additional health bindings omit the flag and use explicit connection selection.
Repeating an identical successful bind preserves already-rotated secrets. A failed
initial credential installation leaves a disconnected reservation; retry the same
binding or install matching credentials explicitly. No failure selects another slot.

Withings binding copies the OAuth JSON from `WITHINGS_TOKEN_FILE` (or the existing
helper default) plus the configured application ID/secret. If `userid` is absent,
`pete withings-auth` / `pete withings-code` remain the explicit bootstrap OAuth
helper. `withings-code` only writes that candidate file; it does not overwrite a
bound connection. `refresh-withings` now refreshes the bound legacy connection.
Bootstrap helper output is not an instruction to rebind an existing source.

Dropbox binding performs authenticated **read-only** account/folder discovery.
Include `--account-id` with the reviewed Dropbox ID. A matching email or display
name conveys no authority. See [Dropbox recovery](dropbox_qualification.md#recovery)
for verified re-authorisation and the separate backup destination.
`--start-after` is required and timezone-aware. It creates a new connection
checkpoint in the same transaction as registration, rather than copying the old
global `ImportLog`. Choose the cutoff for this source deliberately. Files strictly
newer than it will be read under the new explicit source authority, even if those
files contain older observation dates. Existing database rows are not attributed
by this operation; colliding Apple workout UUIDs in another/null ownership lane
fail the bound import without advancing its checkpoint.

The bind result prints the connection UUID, never credentials. Lifecycle and
manual source execution use that ID:

```bash
pete connections disconnect withings CONNECTION_UUID
pete connections reconnect withings CONNECTION_UUID --credentials-file /protected/candidate.json
pete connections rotate wger CONNECTION_UUID --credentials-file /protected/candidate.json
pete connections ingest withings CONNECTION_UUID --days 8
pete connections ingest dropbox CONNECTION_UUID
pete connections ingest wger CONNECTION_UUID --start 2026-09-01 --end 2026-09-07
```

`rotate` and `reconnect` install the same-account candidate and set connected=true;
the runtime still refuses inactive profiles. They retain IDs, timezone, folder
identity and checkpoints. Candidate JSON is a credential object (not a credential
store envelope), kept in a protected file, never a command-line token argument:

- Withings: `userid`, `client_id`, `client_secret`, `refresh_token`, optionally
  `access_token`/`expires_at`. The OAuth helper's token-only output needs the matching
  application fields explicitly supplied before reconnect; global config is not
  consulted by rotation.
- Dropbox: `app_key`, `app_secret`, `refresh_token`; account, namespace and both
  folder IDs are verified again with read-only provider calls.
- Wger: `account_id`, `installation_id`, `server_url` exactly matching the binding,
  plus `api_key` or `username`/`password`. Supplying those identity fields is the
  operator's same-account attestation; the client cannot independently prove it.

## Runtime selection, dates and retries

`application/provider_connections.py` owns lifecycle and trusted factory selection;
`connection_repository.py` uses the existing DAL pool. Composition providers accept
an explicit profile and/or connection ID; if both are given, both must match.
An omitted ID selects only the durable legacy slot. Missing/disconnected/inactive
bindings, missing/corrupt/swapped credential envelopes, unavailable storage and
provider identity mismatches fail closed. No scoped client reads environment
credentials as a retry, changes its owner, or writes to a null owner.

Production DI, standalone catalog/plan generation, sender, stored replacement,
workout sync, status, Withings refresh and Apple `build_ingestor` use these factories.
Manual `connections ingest` carries its ID throughout its operation. [Step 16 jobs](profile_command_contracts.md)
enumerate active profiles and freeze the exact available source identities.
Omission inside a command can select only its retained source for that provider.
Absent, disconnected and disabled bindings cannot redirect to another slot. Low-level
unbound client constructors remain for explicit injected contracts and the trusted
`scripts/inspect_withings_response.py` diagnostic, which imports no observations.
They are not operational default factories or a scoped-failure fallback.

Daily sync derives Withings writes from its binding and Apple writes from its
own binding. A profile command requires all selected sources to belong to its
one retained profile. The unscoped adapter alone can use different owners. Bound Apple
writers validate the connection/profile pair. Wger client query windows and the
ingestor's normalization use the same immutable source timezone; daily sync uses
that timezone for the default Wger window. Withings uses the bound timezone for
day boundaries (including DST). **Use UTC to preserve its old daily-bucket policy**;
choosing another zone deliberately affects new reads, not existing records.
Later profile/global timezone/default changes do not alter these source policies.

Apple retains HealthAutoExport's timestamp offsets and pre-aggregated daily labels;
it does not reinterpret an exported daily total into a different timezone. Its
bound timezone records the configured export convention. Workouts retain UTC
instants; current profile readers may render them in the profile timezone. Folder,
timezone and initial-cutoff changes require a separately reviewed source policy,
not an in-place rebind. Command-relative windows use the saved local date.
The provider continues to interpret those day labels in its immutable zone.

Each bound operation takes a PostgreSQL row lease and checks persisted profile
activity. Withings daily writes, Apple ingest transactions and Wger reconciliation
hold the lease across the operation; client HTTP/token calls reuse it. Disconnect
waits for work already holding the lease. Subsequent work refuses the disconnected
binding. Separate sources can proceed; same-source refresh/ingest/lifecycle work
serializes across processes. Profile deactivation waits for an active lease too.
The command contract lists the shared provider and warehouse locks. PostgreSQL `NO KEY UPDATE` permits checkpoint foreign-key checks while
serializing lifecycle writes. Operations need pool capacity for the lease plus
their existing data transaction.

Bound Apple imports always scan their pinned folders from the committed source
watermark; speculative in-memory Dropbox cursors cannot skip a failed replay.
The existing conservative timestamp-group coordinator remains unchanged. Data
and checkpoint writes commit together, and checkpoints advance monotonically.
One failed source never advances another's checkpoint. The watermark still uses
the retained per-source row; a missing row fails closed rather than replaying from
the legacy epoch. It selects files using
strictly newer **client modification timestamps**, not an exhaustive file/revision
ledger: late uploads with older/equal timestamps need an explicit replay policy.
13a does not claim lossless historical discovery or solve that existing limitation.

## Credentials, retention and rollout limits

`PETEEEBOT_CONNECTION_SECRETS_DIR` defaults to `~/.config/pete_eebot/connections`.
Files are named by connection UUID, contain the immutable identity envelope, and
are replaced atomically after flush/fsync. POSIX temp files are mode 0600 and the
new directory is 0700; reads reject group/other file access. Windows relies on a
protected directory ACL, which the operator must configure. No custom encryption
or external vault was added. Protect filesystem and database backups and deploy
all workers with the same credential directory and database. Moving the directory
without preserving the exact files causes failure, not legacy fallback.

Withings reads the latest file while holding its database lease, verifies refresh
`userid`, and persists rotated access/refresh tokens before reporting success.
Write failures propagate. Existing clients reload changed credentials; Wger drops
cached JWTs when login credentials change, and Dropbox rebuilds its SDK session
after rechecking changed credentials. A lost refresh response, disk failure after
provider rotation, or crash between file replacement and DB lifecycle commit is
not a distributed transaction: same-source retry/reconnect may be needed. Identity
never changes and another account's secrets are never tried. Atomic file/DB crash
fault injection and Windows ACL administration were not live-tested.

Disconnect is local execution suspension, not provider revocation. Credentials,
connection identity, checkpoints, existing observations and remote resources are
retained; there is no automatic purge or provider deletion. Revoke at the provider
separately when intended. Hard deletion, erasure, transfers, source replacement,
historical attribution and installation restore reconciliation require a separate
reviewed policy. 14 owns ambiguous historical Wger evidence/derived-result review;
18 owns compatibility retirement. No historical ownership is inferred here.

Only the immutable Wger legacy slot can construct an operational client.
Additional registered Wger connections are **execution-disabled**, even after the
legacy source disconnects or profile defaults change. Registration/credential
storage is not activation. 13b selects exports from the persisted plan owner,
requires a matching immutable binding and retains the same second-account gate.
Null-owned plans are now export-ineligible; old export history is retained without
adoption. New exports journal writes and acknowledged IDs, verify staging before
promotion, and retire only the recorded predecessor. Names/dates/public visibility
confer no authority. See [the export contract](wger_export_contracts.md) for the
explicit transition, UUID catalog check, retry keys, lost responses and recovery.

14 now writes source-owned observations, raw responses, omissions and durable
window coverage into separate evidence tables. Scoped empty imports retain other
sources and all legacy history; managed assessment/calibration use leased owned
inputs. Pre-14 owned results/TMs are retained and quarantined without attribution.
[15](scoped_strength_facts.md) excludes legacy TMs for every persisted profile.
[18](compatibility_retirement.md) excludes mixed derived readers. Additional
Wger execution stays disabled. Legacy
strength views do not include the new owned imports. W02 UUID rules remain
unknown-only production seeds; empty repetition evidence never proves zero activity.
[Scoped strength](scoped_strength_facts.md) governs reports.
[17b coordination](unified_global_planner.md) reads the leased window without
adding a credential, changing account eligibility or contacting Wger. See [13a's handoff](refactor_handoffs/13a.md) for exact verification.

## J02 · JEFIT offline connection

Revision `20261214_j02_connection` admits one explicit JEFIT account per
profile. The fixed service has no configurable server or installation.
Reserve a positive canonical decimal account for life, even after disconnect.
No legacy slot, default selection, environment PAT, login or password.
Do not supply a real token. No operational verifier or transport is installed.

The profile management service's `bind_jefit` accepts an expected account,
profile, source zone and candidate PAT in memory. Only an independently
corroborated account and explicitly read-only scope for that token can reach
the [offline identity probe](jefit_rest_contract_v1.md). Every returned owner
must agree. A failed first check creates no reservation. Registration starts
inactive. Activation installs only the PAT in the protected UUID envelope.
Use the same authority and proof for explicit same-account rotation or
reconnection. A failed rotation leaves the previous file intact if verification
fails. Recover interrupted file/DB changes by checking that same reservation
under lease. Never delete, transfer or edit identity to resolve a conflict.

The client checks the current envelope and repeats proof under lease, returning
only the account ID. A revoked PAT fails the operation without another request.
Disconnect stops further use and retains ownership. Provider revocation is
separate. No sync, scheduler registration, write, session storage or historical
adoption. All Wger execution restrictions continue.

[J03](jefit_evidence_contracts.md) adds separate synthetic storage under
the J02 lease. The probe continues to discard its body. No production caller,
activation, credential change or additional provider permission.

## J06 offline fence

The legacy Wger slot remains reserved. The source lease rejects execution
for a fenced owner before credentials are loaded. Only a local history read
ending strictly before the source day may use the existing connected,
active legacy slot under lease. No credential or fallback is required for
the switched health/report graph. JEFIT verification, protected token
access and inactive unverified bindings are unchanged. See the
[rehearsal checklist](operator_guide.md#j06-offline-rehearsal-checklist).

For either disposable transition, hold the registration barrier and take
`FOR NO KEY UPDATE NOWAIT` on all of the owner's source rows until commit.
This conflicts with ordinary source leases even outside job execution,
including a permitted Wger history read. A busy row aborts the transaction.
An independent sibling lease need not drain for this row check. The global
job, command and pending-work checks still apply. No live setter exists.

## J06V protected transport

The [bounded HTTPS adapter](jefit_rest_contract_v1.md#j06v-extension-v11)
refuses network access before connecting. Offline doubles exercise the same
protected UUID envelope, source lease, owner check and per-attempt read-only
attestation. No environment fallback or scope inference. The J02 synthetic
probe remains isolated. A real trial requires independently verified account
and PAT scope plus durable quota coordination across all clients.

## J06T inactive trial reservation

Only synthetic fixtures register a dedicated, never-activated JEFIT source
and protected trial credential envelope. The trial uses the original
retained actor, assignment and active-profile checks under the profile
barrier and JEFIT source row lease. It requires an inactive row and separate
positive proof of a trial-only reservation. A disconnected operational row
is ineligible. No existing binding, default or credential is changed.

The independent approval lookup is keyed by retained request UUID. It must
return exact terms, original actor, independently confirmed owner, current
Elite, trial-only status and explicit unrevoked operator consent. Re-read
the protected envelope and independently attest the exact PAT generation,
owner and explicit read-only scope before reservation, again before send
and before accepting a successful comparison. Refuse null scope, rotation,
drift or missing proof. No probe is permitted to bootstrap this proof.
There is no installed issuer, real attestation source, live credential
provisioner or provider connection. Require independent review of these
dependencies and a separate operator decision before any real trial.

## J06L one-process grant

The [isolated console](jefit_trial_operator.md) accepts prior operator
evidence and a current explicit attestation of the supplied token's
read-only issuance. It binds one in-memory credential version to the
independently entered owner and fresh inactive reservation. No token
file, environment fallback, scope inference from GET or remote probe.
The operator must be able to corroborate the exact token independently.
Process exit ends the grant. A local stop marker prevents later sends.
It does not revoke a PAT at JEFIT. No normal provider is activated.

## J06A protected staging

Only a live authenticated owner can stage a version for an active profile
with the same source timezone. The lifetime numeric account reservation is
immutable. Staging leaves it disconnected. The trusted local verifier must
independently bind the exact token to an opaque unique version, account,
read-only scope, Elite entitlement and unexpired proof. HTTP success alone
cannot establish these facts. Revalidate during use, including receipt
replay and history selection. There is no production verifier in this build.

Protect the dedicated service-owned root and version directories at 0700
and identity envelopes at 0600. Restrict backups equally. Keep only version
metadata in PostgreSQL. Disconnect before rotating, invalidate the old
grant, verify the new version and obtain fresh decisions. Never fall back
to an older version. A failed write can leave a disconnected reservation
or orphan directory. Quarantine it and reconcile against the metadata
without printing secrets. No automatic reconnect or credential deletion.

## J06B independent attestation

The [owner console](jefit_read_operator.md) now supplies the J06A verifier.
The root-controlled attestation binds exact PAT fingerprint, independent
canonical account, read-only issuance, Elite and explicit expiry to a fresh
version. This is local human evidence and can go stale. Fail closed on
missing, expired, wrong-owner or unsafe proof. Protect the proof directory
from the service user, restrict the credential root and disable core dumps.
The verifier rechecks the token on replay, capture, projection and at the
transport boundary. Disconnect permanently stops the grant. Upstream
revocation and removal of independent proof are separate custody steps.

## J06D recurring consent

Daily authority requires an immutable policy on a new grant and active
granting owner. Reuse the same protected read-only version for its approved
term. Every exchange and report rechecks the version and independent proof.
Manual, stopped and trial versions gain no daily authority. Shared account
reservations and backoff survive rotation. A source fence additionally
requires an independent decision on the exact grant. Rollback freezes reads.
