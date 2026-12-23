# Native PostgreSQL core Store contract lab

This is a code-level migration milestone and an explicitly isolated disposable
Docker lab, **not** a production deployment mode. The normal admin server
continues to use SQLite. The previous typed
migration rehearsal is separate, and the optional PostgreSQL CDR service is
not reused for configuration state.

The isolated implementation in `backend/postgres_core_lab.py` runs the actual
shared `Store` state methods against constrained native PostgreSQL tables:

- Singleton settings and previous revision, with optimistic revision checks
  and standard SQL conflict-update semantics.
- Database row lock shared by all core write operations, serializing
  configuration edits, credential changes and prompt/snapshot publication.
- Draft rollback, independent SIP credential rotation, audit pruning and
  unchanged generated configuration format.
- Prompt metadata, stable calendar installation identity and separately
  mounted prompt/generated files.
- Dedicated least-privilege application role, explicit database/schema
  identity, driver timeout, parameter binding, and no implicit libpq routing.
- Native account/session schema v2 with original account code, binary password hashes, stable session insertion order, unique enabled extension assignment, MFA/OIDC binding, contact and availability tables. The PostgreSQL lab handles synthetic data only; no equivalent secure-delete claim.
- Native schema v3 adds calendar consent grants and private chat, stable message insertion order, bounded pruning and transactionally coupled revision/account/OIDC revocation triggers. The existing feature methods are used directly in a synthetic lab, not production.
- Native schema v4 adds desk inventory and one-time TLS enrollment, branch fleet telemetry/enrollment and separate signed encrypted delivery. The native database is initialized with the C locale and UTF-8 encoding, preserving existing ASCII case-insensitive name/tag rules. No actual device or branch command is sent.
- Native schema v5 adds preview-only external messaging/history and dedicated personal-line grant storage; stable attempt ordering and transactionally coupled logical revocation of origin and per-owner visibility links. Both the application lab and native schema disallow live carrier messages.
- The actual admin API factory runs in an in-process HTTPS test client against the synthetic PostgreSQL schema, with real route permissions, stale revision denial, encrypted portable backup/restore, restored-session revocation and sanitized state failure. No network listener or live engine/carrier is started.
- Native schema v6 gives committed audit events contiguous transactionally allocated IDs (rather than rollback-prone sequence IDs), and provisions a separate disabled-by-default audit-reader role with narrowly scoped read grants.
- Startup structural catalog verification requires exact owned tables and table/sequence privileges, immutable identity column privileges, no inherited roles, active scoped revocation triggers, exact provisioned trigger function-body digests and three required valid uniqueness indexes. It is not full PostgreSQL schema attestation and does not prevent a bootstrap administrator from changing a running database.
- Local core-lab marker preventing accidental SQLite initialization in the
  same directory. An existing SQLite database or sidecar is refused.

The native CI workflow initializes a disposable PostgreSQL 17 database and
uses the real Store methods to verify concurrent revision conflicts,
transactional rollback, credential rotation, generated configuration, prompt
upload/removal, audit, identity stability and database role restrictions.
The fixed loopback port is reserved for this synthetic database in CI. No
production PBX port, existing database, customer data or credentials are
involved.

## Still required before enabling the admin API

The synthetic named-account/session contract now uses native PostgreSQL;
production account/session migration, endpoint integration, full API
permission tests and retention/security acceptance remain open. Production external messaging, the isolated inbound-message store, production
application API integration and remaining direct database consumers
need independent native implementation and tests. SQLite
secure-delete semantics cannot be silently mapped to PostgreSQL MVCC/WAL;
retention, encrypted storage and deletion requirements need explicit design.
Tools that currently read the SQLite file directly (deployment checks,
physical recovery and scheduled backups) need PostgreSQL-aware implementations.
A separate native signed-audit reader is now provided for the fixed loopback
lab only; private-network deployment and independent scheduling remain open. An offline migration needs exact constraints,
stable identities, secret handling, and application-level verification.
Filesystem publication must also be reconciled against database commit
failures before a production rollout. HA additionally requires fencing,
replication, failover and independent recovery acceptance. Do not connect this
lab class to the running PBX or treat it as a supported migration target.


## Disposable Docker runtime lab

Use a new **Linux-only disposable** Compose project, never the active PBX
project or any existing state/generated volumes. This overlay uses a separate
PostgreSQL 17 image/database with schema v6, fixed private network and restricted
application role. It starts the same admin application through the explicit
lab factory. Asterisk is profile-disabled, and production external integrations,
scheduled backups, existing SQLite state and incompatible or already-used
unselected PostgreSQL targets are refused. No public PostgreSQL port is mapped.

Prepare two independent 64-character lowercase hexadecimal passwords in
protected files outside Git (separate app and bootstrap passwords). Only the
app password is mounted in the admin container. Set their absolute paths in
`PBX_CORE_LAB_APP_PASSWORD_FILE` and `PBX_CORE_LAB_BOOTSTRAP_PASSWORD_FILE`;
the files must be readable by their respective unprivileged container UIDs.
Use a separate random `PBX_ADMIN_TOKEN` and an unused loopback admin port.
For example, after preparing those values:

```sh
export PBX_ADMIN_PORT=18091
docker compose -p pbx-core-postgres-lab -f compose.yaml -f compose.core-postgres-lab.yaml up -d --build --wait admin
```

Access `http://127.0.0.1:18091` for the disposable synthetic UI. The
`/livez` endpoint measures process liveness, while `/readyz` and the existing `/healthz` check the
selected database and returns 503 on failure. The persisted UUID in
`core-postgres-lab.identity` prevents opening the state volume with SQLite
and prevents selecting a different database. Unavailable PostgreSQL is
reported as unavailable, never replaced with a new SQLite database.

No live carrier, real desk phone, branch network, recovery or external
identity provider is to be used in this lab. The overlay is not supported with
other production overlays. The existing SQLite-specific deployment-check,
independent audit checkpoint, physical and scheduled volume recovery helpers
cannot operate against this lab database. Do not remove or overwrite an
existing project or database to initialize it. Portable encrypted
configuration backup and restore include a bidirectional SQLite/native rehearsal fixture using the same API, count-only preview, actual login and content-addressed greeting verification. A complete native
database migration, on-host credential/retention design, coordinated backup,
PITR, HA and Windows-host deployment remain open.

## Independent native signed-audit rehearsal

Schema v6 provisions `pbx_core_lab_audit` with NOLOGIN by default; a
disposable bootstrap operator may provision independent credentials for
the native loopback CI reader. The reader is never given the admin or
bootstrap password or access to configuration data or account tables. It
validates its own grants, schema version and explicitly pinned database
UUID inside one repeatable-read, read-only transaction, signs the existing
checkpoint format and refuses gaps or oversized audit evidence. Existing
checkpoint verification and independent overlap/archive tools can verify
the signature without access to PostgreSQL. Audit IDs are allocated
under the same settings lock and rolled back with the action.

The loopback-only signer command is:

```sh
python backend/postgres_core_audit.py --password-file /protected/audit-password \
  --key /protected/signing.pem --instance synthetic-core \
  --database-uuid YOUR_VERIFIED_LAB_DATABASE_UUID
```

The native fixture provisions its separate temporary password, verifies
signatures and overlap after a rolled-back event, rejects the wrong
database UUID, and checks actual forbidden reader queries. Do not enable
the reader on a real PBX or mount the signing key into the admin container.
This does not provide immutable storage or prove the database was never
tampered with. Existing v5 disposable databases are intentionally not
upgraded in place.

## Rollback-only native constraint migration rehearsal

The independent staging importer verifies generic typed PostgreSQL tables.
The new rehearsal additionally exercises the actual constrained core schema
using the fixed loopback lab app role, an explicitly pinned target UUID and
the already-protected, sanitized **synthetic offline** SQLite copy:

```sh
python tools/postgres_core_rehearsal.py --source /protected/pbx.sqlite3 \
  --password-file /protected/app-password --database-uuid YOUR_VERIFIED_LAB_DATABASE_UUID \
  --confirm-synthetic-offline-copy
```

The target must be a pristine disposable schema v6 database with no running
application writers. All mapped native rows are checked against exact
column/type contracts, native constraints, source-revision and audit
continuity, linked preview-message history and account/extension assignment.
Numeric generated attempt order is explicitly assigned using SQLite rowid
order, avoiding sequence consumption during rollback. The target calendar
installation UUID/namespace stays independently generated. Source greeting
metadata is checked but no WAV bytes are copied; this is not a full media
validation. The tool returns only counts, revision and digest, and proves the
target is still pristine in a new transaction after rolling back all writes.

Even a rolled-back PostgreSQL transaction can leave data in WAL or
database files. Use synthetic test data only, not real PBX secrets or
customer data. Never run this against the live PBX. Durable import, complete
file reconciliation, operational acceptance and recovery remain separate work.

## Durable synthetic offline import

For **disposable Linux lab data only**, the fixed-loopback native schema can
now receive a durable import of a protected, offline sanitized SQLite copy
and its canonical greeting files. This is a distinct command from the
rollback-only rehearsal. The source must have a nonempty revision, contain
no live state beyond the existing synthetic snapshot contract, and have an
owner-only `prompts/` directory containing exactly the registered WAV files.
All application writers must remain stopped throughout the import. Choose
an independently verified UUID and a never-used target directory under a
protected owner-only parent, distinct from the source.

```sh
python tools/postgres_core_import.py preview --source /protected/source/pbx.sqlite3 \
  --database-uuid YOUR_VERIFIED_LAB_DATABASE_UUID --confirm-synthetic-offline-copy
python tools/postgres_core_import.py import --source /protected/source/pbx.sqlite3 \
  --database-uuid YOUR_VERIFIED_LAB_DATABASE_UUID --confirm-synthetic-offline-copy \
  --password-file /protected/app-password --target-state /protected/fresh-state \
  --plan-digest YOUR_REVIEWED_PREVIEW_DIGEST
```

Preview performs no writes. Import binds the reviewed typed-source and WAV
digest, stages a durable pending marker before writing the database, commits
native rows once and independently reads every mapped table and greeting
back. Message identity sequences advance normally; target calendar identity
is preserved rather than copied. Only after the verified commit and durable
receipt, the normal core identity marker is published and the pending marker
is removed. No generated configuration or Asterisk apply is performed.

If interrupted or refused after staging, preserve the source and isolate
the target directory and database. Both Store implementations refuse the
pending directory. Never delete the marker to force startup, replay the
import, or assume a database transaction did not commit. Discard the
disposable target as a unit and independently provision a new one. The
pending file and receipt are local operational evidence, not a signed
archive or substitute for independent recovery. The lab still uses a fixed
local role and endpoint; this is not a production migration, HA, PITR, or
Windows deployment.

## Encrypted logical disaster recovery — disposable native lab only

The core lab now has a separate, bounded AES-256-GCM authenticated logical
archive for a native PostgreSQL schema v6 database plus canonical prompts.
Stop every application writer and maintain the source isolation for the
whole capture. Use only sanitized synthetic records and a fixed-loopback
lab role. This does not back up the Asterisk engine, voicemail, original
CDRs, recordings, generated state, physical cluster/WAL, secrets outside
the database, or live provider state.

The capture verifies the independently pinned native UUID, schema and
catalog, then uses the shared singleton lock and exact typed rows, ordered
preview messaging history, valid configuration, prompt registry and canonical
WAV verification. Existing sessions, transient MFA enrollment, OIDC
bindings, site and delivery grants, chat and personal messaging grants
are omitted without changing the running source; claimed-device fields
are reset in the archive. Password hashes, SIP credentials, enrolled MFA
seeds, historical audit, private and shared contacts and synthetic preview
message history are sensitive: keep the encrypted archive and a separate
owner-only passphrase outside the checkout.

A fresh target must have an independently provisioned **different**
database UUID and no prior revision, data or state directory. Preview
authenticates and validates the entire archive without writes, binds its
exact ciphertext digest and target UUID into a review digest, then restore
uses one native transaction, a persistent interruption marker and independent
committed readback. The target's calendar namespace stays newly generated.
Restore never generates or applies Asterisk. The same pending-marker refusal
as the durable SQLite import prevents either Store from opening interrupted
state. Never reuse the pending directory or delete its marker to force startup.

```sh
python tools/postgres_core_recovery.py backup --state /protected/source \
  --archive /protected/recovery.pbxcore --passphrase-file /protected/archive-passphrase \
  --password-file /protected/source-app-password --database-uuid SOURCE_LAB_UUID \
  --confirm-synthetic-offline-lab
python tools/postgres_core_recovery.py preview --archive /protected/recovery.pbxcore \
  --passphrase-file /protected/archive-passphrase --database-uuid FRESH_TARGET_LAB_UUID \
  --confirm-synthetic-offline-lab
python tools/postgres_core_recovery.py restore --state /protected/fresh-target \
  --archive /protected/recovery.pbxcore --passphrase-file /protected/archive-passphrase \
  --database-uuid FRESH_TARGET_LAB_UUID --password-file /protected/target-app-password \
  --plan-digest REVIEWED_PREVIEW_DIGEST --confirm-synthetic-offline-lab
```

Disaster recovery acceptance in native CI uses a distinct disposable cluster,
verifies the original source session remains unchanged, restores into a
new database UUID, checks all revoked tables are empty, tests actual account
login and greeting bytes, confirms later generated message identities,
and rejects restoring a second time into the used target. These are precise
synthetic conditions rather than production acceptance. Existing audit rows
are preserved, but the new installation must establish a new independently
reviewed audit signer/anchor; this is not an unbroken signature chain for
the original source. Production encrypted off-host retention, physical
point-in-time recovery, RPO/RTO measurement, replication, fencing,
automated failover and multi-volume consistency remain separate.

## Disposable streaming replica rehearsal

For the native **synthetic CI-only** PostgreSQL 17 pair, the control-plane
Store now refuses both a recovery server and a read-only primary on every
new connection. A writable server is not proof of sole leadership: two
writable primaries would still risk split-brain.

The standalone read-only probe is restricted to loopback ports 55433
(primary) and 55434 (physical standby) with the existing restricted lab
role and an independently reviewed common database UUID. With all data
writers stopped and the dedicated disposable pair already configured:

```sh
python tools/postgres_core_replica_probe.py --password-file /protected/app-password \
  --database-uuid LAB_UUID --confirm-synthetic-quiesced-lab
```

The result requires two equal source observations around a standby sample:
the same immutable identity, revision, configuration digest, audit
high-water, and a standby replay LSN at or beyond the source flush LSN.
The digest and raw configuration are not emitted. Connection and position
failures refuse the observation. The tool never changes the databases;
it reports that fencing and promotion are not verified or authorized.
This sample does not establish complete cross-volume consistency, a
replication SLA, future replay, or exclusive primary status.

The new **PBX native PostgreSQL fenced failover lab** workflow uses a private
disposable Docker network, localhost-only ports, a separate authenticated
replication role, and a physical streaming standby seeded by
`pg_basebackup -R`. It writes synthetic state after standby creation,
requires matching replay evidence, verifies Store startup refuses the
standby, stops and removes only the specifically labeled no-restart CI
source, checks the old endpoint is unavailable, then explicitly promotes the
standby using `pg_ctl`. The fixture opens the same protected state directory
and identity through a test-only fixed endpoint, checks committed draft and
audit history and actual account login, and verifies the next revision
commits while a stale write is refused. Physical replication retains
sessions, unlike logical disaster recovery; this is not approval of
production credential retention or any actual media/call continuity.

Never run the CI promotion fixture against an actual PBX. Production
automatic failover still requires external quorum/fencing, independently
verified replication and RPO/RTO policy, encrypted database links,
operator-approved endpoint selection, failback/reseed, Asterisk and shared
media consistency, and independent target acceptance. No automatic
promotion or endpoint failover is enabled.

References: [PostgreSQL 17 basebackup](https://www.postgresql.org/docs/17/app-pgbasebackup.html),
[recovery and WAL inspection](https://www.postgresql.org/docs/17/functions-admin.html#FUNCTIONS-RECOVERY-CONTROL).
