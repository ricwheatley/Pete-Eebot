# Authoritative database schema management

The current head is `20270104_body_measurements` (revision 64). The transactional
migration adds an empty `body_measurements` table for manual tape and skinfold
history. The runtime role needs SELECT and INSERT. Include revisions with
profiles and auth users in private backups. On a restored clone, verify
the latest reading for each profile and date, including corrections.
Repair forward with this manifest. Older binaries reject the newer ledger.

Revision 63 was `20270103_meal_visibility`. This transactional
migration adds a deletion timestamp and saved slot ownership to `nutrition_log`.
It copies the original slot and date from existing log receipts without
changing revisions. The unique daily slot index now applies to active meals.
Deletion and restoration append receipts with the actor and prior revision.
Keep both tables together in private backups. Existing table grants suffice.
Check the active totals, deleted list and restoration of a synthetic meal
on a private clone. Repair forward on revision 63. An older reader could
include deleted food in totals and rejects the new ledger.

Revision 62 was `20270102_coaching_focus`. This transactional
change adds an optional focus to `talk_preferences` and requires at least one
setting per row. Existing reply preferences, grants and backups carry forward.
Check both fields on private restore. Repair forward on revision 62.

Revision 61 was `20270101_native_talk`. The additive
migration creates empty account and profile scoped conversation tables.
The runtime role needs SELECT, INSERT and UPDATE on `talk_turns` and those
privileges plus DELETE on `talk_preferences`. Include both in private
backups with the owning auth users and profiles. Repair forward with
the current manifest. A revision 60 binary rejects the newer ledger.

Revision 60 was `20261231_product_labels`. This additive
migration creates an empty profile-owned label history. Grant the runtime
role SELECT and INSERT on `food_product_labels` if roles differ. Include it
with food_receipts, nutrition_log and user_profiles in private backups and
check pinned product revisions on restore. No labels are seeded. Repair
forward on the new manifest. A revision 59 binary rejects a newer ledger.

Revision 59 (`20261230_food`) added the empty
`food_receipts` table for saved meal versions and native nutrition receipts.
The runtime role needs SELECT and INSERT. Keep this table and nutrition_log
together in private database backups. Test their relationship on restore.
Disable access or repair forward on the current manifest. The revision 58
binary rejects the later ledger.

Revision 58 was `20261229_ai_usage`. The transactional
upgrade adds an empty, profile-owned usage ledger and two indexes even when
AI is disabled. Include it in private whole-database backups and restore
checks. A separate runtime role needs SELECT, INSERT and UPDATE on ai_usage.
Roll back functionality by disabling AI on this manifest. A revision 57
binary refuses a newer ledger. Never delete migration history.

The preceding revision was `20261228_training_retirement` (revision 57).
[Review R3](training_retirement_handoffs/R3.md) before release. The normal
upgrade takes a one-time snapshot of verified JEFIT cutovers. It deactivates
owned plans and cancels active strength episodes and stages, retaining their
previous state and the grant in `training_retirements`. Keep this table in
private backups. The release page reads aggregate counts. Where roles differ,
verify the runtime role can read the new table and the migration role can lock
the source tables and replace the profile SQL functions. No new configuration.

A five-second lock timeout or failed reconciliation aborts this revision.
Check the actual ledger and readiness after any failure. Profiles skipped at
upgrade need a reviewed follow-up. The runner never repeats a committed
revision. The R2 manifest rejects a revision 57 ledger. Preserve the new
manifest and guard in forward repairs. Never remove a ledger entry, restore
an old active flag in isolation or use an old binary against the new schema.

Revision 56 was `20261227_coach_evidence`. It adds append-only
routine revisions and owner approvals. Apply the transactional migration before
enabling the new report contract. The routine refresh trigger starts history at
the first successful refresh. There is no backfill, new grant or food log change.
The ingest role needs insert and sequence access for the revision trigger.
Protect both tables as private profile data in backups.

Revision 55 (`20261226_nutrition_write_access`) adds
a nullable `writes_enabled_at` timestamp with no default. All existing
pairings retain their profile and credential and remain read-only. New
pairings always start read-only. The application role also needs UPDATE on
the pairing ID and timestamp to change permissions. The normal backup and
transactional upgrade apply. Disable writes before restoring an older backup
and check the restored permissions before reactivating the Site.

Revision 54 (`20261225_nutrition_reader`) adds a table that
starts empty. Only a signed-in owner can pair a credential fingerprint with
one active profile for read-only nutrition access. Existing meal data and
environment-managed credentials are unchanged. The runtime role needs
SELECT, INSERT and DELETE on `nutrition_reader`.

Revision 53 (`20261224_apple_push`) adds feed token
hashes, delivery receipts and per-profile sync selection. It does not issue
tokens or change existing Dropbox ingestion.

The previous head was `20261223_jefit_continuous` (revision 52). It adds an
append-only activation record for ongoing daily reads. Existing manual limits,
shadow grants and cutover decisions remain intact. No account is enrolled by
the migration. The original account rate, stop and credential checks remain.

Revision 51 (`20261222_jefit_authority`) snapshots
the unowned daily load series, preserves original evidence and plan keys,
and adds `archived_strength_sets`, `jefit_daily_reads` and `jefit_routines`.
The global refresh reads the snapshot. Profile calculations use the scoped
history reader. Applying this migration does not connect a provider or move
a profile boundary. See [JEFIT operations](jefit_read_operator.md).

An earlier head was `20261221_repeat_summary` (revision 50). The function
recreates only its session-local scratch table before each refresh. Upgrade
before using an unpatched application. The two refreshes and body age update
remain atomic. No historical ownership or persistent data is changed.

The preceding head was `20261220_j06d_daily` (revision 49). This transactional
migration creates an empty append-only daily policy table referencing
existing limits and probes its retention trigger. No older grant is enrolled.
Preserve all prior checksums, evidence and stops. Upgrade through the
authoritative runner only after separate approval and a verified backup.
Never remove the policy table to revert a deployment.

Revision 48 is `20261219_j06b_limits`. The transactional
migration adds an empty immutable limit table, a capture reservation guard
and probes for both triggers. No grants or limits are inferred. Prior grants
without limits cannot capture or project history. Keep all 47 prior checksums
and every reservation. Restore and run the authoritative upgrade and probes
in isolation first. No live migration or trial upgrade is authorized.

Revision 47 is `20261218_j06a_readiness`. This transactional
migration adds six empty tables for credential metadata, read decisions,
cutover decisions, owner reviews and stops. Eight trigger checks cover
retention, digest binding and disconnect. The existing trial reservation
and import guards also admit the distinct bounded capture operation.
There is no token column, grant seed, fence insertion or schedule change.
Preserve every earlier checksum. Test only on isolated restores and keep
production migration separately authorized. Never upgrade the closed trial.

Revision 46 is `20261217_j06t_trial`. The transactional
migration adds empty reservation, result and receipt tables. The readiness
probe checks their retention triggers and the trial source guard. It seeds
no authority, edits no earlier checksum and enables no traffic. Restrict
these tables, targets and dumps to authorized operators. Keep unresolved
reservations and throttle deadlines across recovery. Use the authoritative
runner on an isolated restore and follow [trial recovery](durable_operation_recovery.md#j06t-trial-stop).
No production migration or downgrade.

Revision 45 is `20261216_j06_fence`. This transactional
revision adds empty per-profile switch and rollback tables and probes their
retention triggers. No backfill, activation or change to the 44 existing
checksums. Only disposable fixtures insert rows. Use the
[drain, backup and recovery checklist](operator_guide.md#j06-offline-rehearsal-checklist).
Older binaries lack the execution fence. Keep workers stopped on rollback.

Revision 42 is `20261213_w05_rest`.
It adds immutable [profile rest revisions](profile_rest.md) and checks
workout rest groups and seconds without backfill. All 41 predecessors and
manifest checksums remain intact. Drain workers and preserve a verified
backup, later edits and external effects for isolated rollback.

Revision 41 is `20261213_w04_performance`.
All 40 previous SQL files and manifest checksums are unchanged.
The transactional migration permits null plan reps only for structured timed
prescriptions and enforces separate repetition, time and omission shapes on
owned evidence. Existing rows stay unchanged. See [W04](exercise_performance_contracts.md).
Drain workers and back up before upgrade. For rollback keep writes disabled,
reconcile pending provider operations and restore the matching backup in
isolation. Preserve subsequent observations, command receipts and journals for
reconciliation before cutover. Older binaries cannot interpret timed rows.

Revision 40 is `20261213_profile_equipment`.
It adds the append-only [profile equipment](profile_equipment.md) table.
All 39 previous SQL files and checksums stay intact. Verify head and configure
equipment before enabling loaded generation or Wger export.

[18 retirement and recovery](compatibility_retirement.md) keeps all 39 revisions and
requires no new SQL. Revision 39 adds immutable command targets, private recipient bindings, message and
delivery journals, nullable job links and unique owned plan receipts. Composite
ownership checks and retention triggers reject reparenting. All 38 predecessor
files and checksums remain unchanged. There is no historical backfill.
See [command rollout and recovery](profile_command_contracts.md) before
activating workers or cron. Use the runner below for every upgrade.

Deliverable 15 adds revision `20260909_scoped_strength_completion` for explicit
local completion reports, exact-workout correction pointers and profile/source-owned
difficulty grants. Composite FKs retain plan/week/workout/profile identity; immutable
history triggers and grant predecessor/interval checks prevent destructive or
cross-owner state changes. The migration creates no reports or grants and leaves
global unlock history, null/owned TMs and quarantined records unchanged. All prior
SQL checksums remain intact. Use the runner and guarded disposable database below;
see [the completion contract](strength_completion_contracts.md) for semantics.

Pete-Eebot uses a PostgreSQL-specific ordered SQL runner. `pete_e/migrations/manifest.json`
is the authoritative order and checksum list, and `petee_schema_migrations` is the
database-side revision ledger. Alembic was evaluated but not selected: the project
has one linear, hand-written PostgreSQL SQL history and no ORM metadata, so Alembic
would add a dependency while still wrapping the same raw SQL. The smaller runner
provides the required locking, transaction, checksum, adoption, and verification
guarantees directly.

Do not apply files in `pete_e/migrations/` with `psql`. Do not edit an applied migration.
Add a new ordered SQL file and manifest entry instead.
Checksums use UTF-8 SQL with line endings normalized to LF, so the same revision
identity is preserved across Windows and Linux checkouts.

The profile-running-goal migration deliberately creates only the empty,
profile-keyed table. It does not copy environment settings during upgrade or
startup. See `profile_running_goal_migration.md` for the explicit operator
bootstrap and fallback behavior.

The profile-strength-evidence migration adds nullable profile foreign keys to
the existing `training_max` and `strength_test_result` tables. It deliberately
does not backfill historical rows: null ownership is the compatible legacy
global history. Profile deletion cascades owned evidence, while legacy rows are
unaffected. Partial unique indexes keep profile and legacy training-max retries
deterministic.

The profile-nutrition migration adds nullable `nutrition_log.profile_id` at the
aggregate root with `ON DELETE CASCADE` for owned rows. Historical rows are not
backfilled because the previous schema has no authoritative ownership source;
they remain the null-owned compatibility lane. Profile/date and profile/ID
indexes support scoped aggregation and explicit-ID updates. Fingerprint and
client-event uniqueness are split into owned and null-owned partial indexes so
idempotent retry lookup cannot cross profile boundaries. The application now reads only exact owners. No username,
request metadata, source label, context, or current default is used as a
migration-time ownership guess.

The structured-running migration adds only nullable `Workout.profile_id` with a
profile/start-time lookup index. Apple `workout_id` remains the provider UUID
primary key. Historical workouts are not backfilled or reassigned, and Wger
tables are unchanged. A foreign key uses `ON DELETE RESTRICT` so deleting a
profile cannot silently orphan or erase source workout history.

The W02 exercise-performance migration creates shared catalog rules keyed by
exercise UUID, independently of installation-scoped numeric catalog IDs. Existing
UUIDs receive explicit unknown metadata; no kind/side/duration is inferred from
names or programming seeds, and no historical plans/logs or ownership change.
Catalog sync seeds only missing rules and preserves reviewed overrides. Rules
survive catalog removal intentionally. Use the authoritative runner; see
[performance contracts](exercise_performance_contracts.md) for the DAL curation
boundary, canonical units, constraints and compatibility limits. The additive
table is compatible with the previous binary; no schema downgrade is required
for a binary rollback (normal startup schema-version gates still apply).

The 13a migration `20260907_profile_provider_connections` creates an empty immutable
provider/profile registry and source-keyed Dropbox checkpoints. It copies no
credentials, historical ownership or `ImportLog` state. Database constraints reserve
one lifetime source per provider/profile and one owner per account/Dropbox namespace;
a trigger prevents identity updates/deletion, including after disconnect. Existing
health/Workout/Wger/plan/catalog rows and previous SQL checksums are unchanged.
Bootstrap with the explicit local `pete connections bind-configured` transition in
[provider connection contracts](provider_connection_contracts.md), never by startup
or migration guesses. Only the immutable Wger legacy slot is executable. The
additive schema retains old data, but binary rollback must respect ledger gates
and must not restore default-following ingestion in a multi-profile installation.
No downgrade or production rollback was performed.

The additive 13b revision `20260907_wger_connection_exports` creates empty export
installation/source, intent, operation, object and current-week tables. It retains
`wger_export_log` and all historical plan/evidence rows unchanged. Composite keys
bind plans, profiles, immutable sources, installation/table-scoped resource IDs and
current routines to their originating intent. Triggers retain immutable provenance,
forward phases and retired mappings; one unfinished intent per connection/week and
one routine per intent are enforced. A plan with export provenance cannot be
reparented/deleted. Null plans cannot export; migration/startup never attribute them.
See [export contracts](wger_export_contracts.md) for same-identity recovery, explicit
unknown-outcome limits and rollback. Use the runner; do not erase the ledger or
manually stamp through an unknown provider outcome.

The 14 revision `20260908_wger_owned_evidence` creates separate source identity,
remote-key reservations, immutable import/row history, current/day pointers and
assessment/input tables. It retains `wger_logs` and does not backfill source
ownership. Composite FKs protect source/profile/installation/table and plan/input
relations. New `source_assessment_id` columns start null; all pre-14 owned
results/TMs are also copied to immutable `strength_evidence_quarantine` and are
excluded from authoritative managed TM reads until scoped recomputation. Null-owned
TM eligibility is unchanged. See [the evidence contract](wger_evidence_contracts.md)
for precise availability, retention and migration decisions. New imports do not
feed legacy derived views. Use the runner and rehearse on a disposable clone;
older binaries may reject the ledger or restore unsafe global reconciliation.
There is no downgrade or tested production rollback. Preserve the ledger and
backups; do not restore operation by deleting provenance or resetting an installation.

## Commands

All commands read the application target from the validated `DATABASE_URL` or
`POSTGRES_*` settings. Write commands use `PETEEEBOT_MIGRATOR_DATABASE_URL` when
it is set, allowing the runtime role to remain DML-only.
Migrations load from the installed `pete_e` package by default. Set
`PETEEEBOT_MIGRATIONS_DIR` only when deliberately validating or applying a
reviewed external migration set.

```bash
pete-schema status
pete-schema preflight
pete-schema upgrade
pete-schema verify
```

- `status` is read-only and reports empty, untracked, stale, invalid, incomplete,
  or head state.
- `preflight` is read-only and permits only an empty database or a valid recorded
  prefix. Deployments stop here for untracked, reordered, modified, or incomplete
  history.
- `upgrade` takes a PostgreSQL advisory lock and applies each pending file in its
  own transaction. The ledger insert is in that same transaction and therefore
  cannot be recorded after a failed or partial migration.
- `verify` uses the runtime role and requires the exact manifest head plus the
  essential auth, session, profile, jobs, web history, nutrition, planning, and
  readiness schema markers.

An empty database needs only:

```bash
pete-schema upgrade
pete-schema verify
```

`upgrade --revision REVISION` is available for release testing. Downgrades are
not supported. The previous-release test revision is recorded explicitly in the
manifest rather than inferred from filenames.

## Existing installation adoption

Never point the development reset command at an existing installation. Adoption
does not replay SQL and does not drop application objects:

1. Stop writes or enter a maintenance window. Record the database host, exact
   database name, deployed Git SHA, and SQL files previously applied.
2. Run `pete-schema status`. An existing installation without a ledger should
   report `untracked`; this is read-only.
3. Take a `pg_dump` backup with `scripts/backup_db.sh`, verify its checksum, and
   restore it into a disposable database. Perform the following checks on that
   restored copy first.
4. Determine the last fully applied revision from deployment records and schema
   inspection. Do not guess. The baseline command checks cumulative structural
   markers and rejects missing or later/non-linear markers.
5. Stamp the confirmed revision with the migrator role:

   ```bash
   pete-schema baseline \
     --revision 20260820_add_readiness_adjustment_idempotency \
     --confirm-database exact_database_name
   ```

6. Run `pete-schema status`, `pete-schema upgrade`, and `pete-schema verify` on
   the restored copy. Check representative retained auth, profile, job, nutrition,
   and plan data.
7. Repeat the exact baseline and upgrade during the production maintenance window,
   then start the new application only after `verify` succeeds.

A fully current legacy installation that already contains the reconciliation
markers may be baselined directly at `head`. A partially applied or non-linear
installation is deliberately rejected. Repair it on a restored clone and create
a reviewed forward reconciliation migration; never stamp through uncertainty.

Baseline checks prove structural milestones, not the historical provenance of
every function body or past data update. Deployment records, backup rehearsal,
and application smoke tests remain required evidence for legacy adoption.

### Retired reset-snapshot installations

The retired `init-db/schema.sql` was not a linear head. Its final repository
version already contained `training_cycle` and `training_plans.metadata`, but it
omitted four nutrition columns and seven application-job lease/recovery columns
from earlier migrations. It therefore cannot truthfully be stamped at any normal
linear revision.

For a database known to have been created from that exact snapshot, rehearse on a
restored copy and use the dedicated adoption profile:

```bash
pete-schema adopt-legacy-reset --confirm-database exact_database_name
pete-schema verify
```

This command requires the exact database-name confirmation, fingerprints every
schema milestone, and rejects partial or different shapes. In one transaction it
applies only the three omitted historical revisions, records those as executed,
records already-present revisions as baseline, and verifies head. It neither
replays the already-present revisions nor drops application objects. If the
fingerprint fails, stop and create a reviewed forward reconciliation on a restored
clone; do not weaken the checks or guess a stamp.

## Roles and privileges

The runtime account needs normal application DML and `SELECT` on
`public.petee_schema_migrations`; it does not need schema `CREATE` or unrestricted
DDL. Full-plan persistence relies on the migration-owned
`ux_training_plans_one_active_profile` and
`ux_training_plans_one_active_legacy` indexes and performs only
`UPDATE`/`INSERT` statements across the three plan tables. Runtime persistence
does not repair rows or create indexes. The migrator account must own the
migrated objects, or be a member of the
role that owns them, because PostgreSQL requires ownership for `ALTER TABLE` and
function replacement. A typical installation uses a non-login schema-owner role,
a login migrator that can assume it, and a separate runtime login.

When introducing a separate migrator to an existing database, review object
ownership on a restored copy. After the ledger exists, grant only its read access
to the runtime role, for example:

```sql
GRANT SELECT ON public.petee_schema_migrations TO pete_runtime;
```

Do not put the migrator URL into the systemd application environment unless the
same protected environment file is also used by deployment; the application
always connects with `DATABASE_URL`.

## Transactions, failure, and recovery

All current revisions use PostgreSQL transactional DDL. Migration files must not
contain `BEGIN`, `COMMIT`, `ROLLBACK`, `VACUUM`, or concurrent-index operations;
the manifest validator rejects them. If a future operation cannot run in a
transaction, design and document a resumable two-phase rollout and extend the
runner explicitly rather than bypassing it.

On failure, PostgreSQL rolls back both the migration SQL and ledger insert. The
old service is left running and `deploy.sh` does not refresh cron or restart the
service. Fix or replace only the unapplied revision, rerun on a restored copy,
then rerun deployment. Never change a revision already present in any ledger.

There is no automatic schema downgrade. Rollback means one of:

- deploy the previous binary when the forward schema is backward compatible; or
- stop writes, restore the pre-upgrade dump, verify its ledger, then deploy the
  matching previous binary.

The tracked deployment always runs a read-only preflight and requires a fresh
local PostgreSQL backup before upgrade. The former emergency bypass is ignored.
The dump must be nonempty and pass `pg_restore --list`. This checks the archive
catalog only. Continue testing restores separately. Only a failure of the
Dropbox uploader can be treated as a warning during backup. The runtime role
must still verify the schema before restart.

## Development reset

Docker no longer auto-loads SQL. Start its PostgreSQL service, then upgrade:

```bash
docker compose up -d db
pete-schema upgrade
```

The only reset workflow is deliberately named and multiply guarded:

```bash
PETEEEBOT_ALLOW_DEVELOPMENT_RESET=1 \
  pete-schema reset-development \
  --confirm-database pete_e_dev \
  --i-understand-this-destroys-data
```

It accepts only loopback connections, development/test environments, and database
names beginning `pete_e_dev` or `pete_e_test`. It drops the `public` schema and
rebuilds empty-to-head. The exact database name must be repeated on the command
line. Data is recoverable only from a backup.

## J02 registry upgrade

`20261214_j02_connection` extends the provider allowlist and requires a
canonical explicit JEFIT account without a legacy slot. It creates no binding,
credentials or evidence. The existing immutable identity trigger, ownership
keys and provider-specific shapes remain in force. Verify both constraints
with the manifest runner. Keep workers drained on mismatch. For rollback
restore a matched pre-upgrade backup, credential directory and release
after preserving later evidence. Never reset or edit the ledger.

## J03 offline evidence

Transactional revision 44, `20261215_j03_evidence`, adds one registry
unique key, two empty tables, three views and retention, target and seal
triggers. It makes no attribution, source registration, grant or backfill.
The readiness probe checks all views, enabled triggers and validated foreign
keys. Use the [evidence contract](jefit_evidence_contracts.md) for access rules.

Keep sync off. Drain writers, protect a matched database and credential
backup and rehearse on an isolated restore. Compare the ledger and source,
Wger journal, receipt and history snapshots. On DDL failure verify rollback,
fix the underlying cause and retry the authoritative upgrade and verify
commands on the clone. On drift stop and prepare a reviewed forward repair.
After a lost storage acknowledgement reauthorize the same target and retry
the identical projected observation. Stop on conflict. Keep corrections as
new revisions. Never rewind a pointer or replay an uncertain Wger operation.
For rollback preserve post-backup observations separately and restore the
matched earlier database, protected files and release in isolation. Verify the
ledger and reconcile intervening work before resuming. No reset, manual stamp,
trigger bypass, downgrade SQL or deletion of source reservations.
