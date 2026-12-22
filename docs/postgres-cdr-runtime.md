# Optional PostgreSQL CDR runtime (lab)

The central PBX configuration, accounts, backup metadata and other control-plane
services still use SQLite. This overlay is the first live PostgreSQL-backed
subsystem: the bounded historical call-detail archive. It is not automatic
migration, HA, streaming replication or a production cutover.

## Isolation and startup

The normal `compose.yaml` and `compose.history.yaml` retain the SQLite archive.
For an entirely new **disposable** project, `compose.history-postgres.yaml` adds
a dedicated nonroot PostgreSQL 17 service with a separate fresh named data volume, no
published database port, and an internal Docker network joined only by the
admin and CDR database. The application uses the fixed `cdr-db:5432` endpoint,
`pbx_cdr_runtime` database and `pbx_cdr_app` role. The bootstrap administrator
is never provided to the app. The image removes the unused upstream root-to-user switching binary because the service starts directly as the postgres user. Versioned schema initialization creates the
tables, unique digest and retention index, singleton cursor and narrowly scoped
table/sequence grants; the runtime role cannot create schemas, alter version
metadata, administer the database or create temporary tables.

Both passwords are independent 64-character lowercase hexadecimal strings
(32 random bytes each), stored outside Git. On Windows, prepare two **new**
files in an ACL-protected directory accessible to Docker Desktop and the
operator. For example, after creating a protected directory:

```powershell
$secretDir = 'C:\PBX-Secrets'
$appFile = Join-Path $secretDir 'cdr-app.txt'
$bootstrapFile = Join-Path $secretDir 'cdr-bootstrap.txt'
if ((Test-Path -LiteralPath $appFile) -or (Test-Path -LiteralPath $bootstrapFile)) {
    throw 'Refusing to overwrite existing credentials.'
}
$rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
try {
    foreach ($path in @($appFile, $bootstrapFile)) {
        $bytes = New-Object byte[] 32
        $rng.GetBytes($bytes)
        $value = [BitConverter]::ToString($bytes).Replace('-', '').ToLowerInvariant()
        [IO.File]::WriteAllText($path, $value, [Text.Encoding]::ASCII)
    }
} finally { $rng.Dispose() }
$env:PBX_CDR_POSTGRES_APP_PASSWORD_FILE = $appFile
$env:PBX_CDR_POSTGRES_BOOTSTRAP_PASSWORD_FILE = $bootstrapFile
```

Protect the host directory and ensure the Docker read-only mounts are readable
by their respective container users. Do not put the credentials in Compose
environment values, URLs or Git. The runtime refuses implicit libpq environment
overrides. The app file is read by the nonroot admin; the bootstrap secret is
mounted only into the database. Trust the local isolated Docker host: this lab
uses password authentication on that private network, not TLS across an
untrusted network.

Use a fresh, reviewed test project and separate non-conflicting admin/SIP/RTP
bindings in its approved environment. For example, **start only the admin and
database** from a prepared disposable environment (not your running PBX):

```powershell
docker compose -p pbx-cdr-lab -f compose.yaml -f compose.history-postgres.yaml up -d --build --wait admin cdr-db
```

Do not combine both history overlays. The current archive selection is
explicit. Selecting PostgreSQL refuses SQLite sidecars and any existing SQLite archive without an exact owner-created import receipt. After successful PostgreSQL initialization, a protected marker in
the state volume binds the selected database instance identity and prevents a silent return to SQLite or an accidental switch to a newly initialized database. Disabling historical
reporting does not delete either archive. Do not delete the marker or volume
to bypass the guard. An explicit offline import procedure is documented below; automated rollback remains separate work. Do not run this overlay on an existing
production project.

## Import an existing SQLite archive into a fresh runtime

Do this only in an **isolated restored test project** after successfully
backing up the original source using the existing encrypted seven/eight-volume
recovery process, before selecting PostgreSQL. Stop all source services,
including admin and Asterisk; no other process may read/write the archive
during the maintenance window. The helper mounts the selected state volume
read-only and the bootstrap credential separately, uses only the private DB
network, and copies the existing owner-only archive into private temporary
storage. Nothing is deleted or changed in SQLite or the original CSV.

Use the same password variables described above and substitute your approved
**restored test project** for `pbx-cdr-migration-lab`. Start the pristine
database only, not admin:

```powershell
$compose = @('-p','pbx-cdr-migration-lab','-f','compose.yaml','-f','compose.history-postgres.yaml','-f','compose.history-postgres-import.yaml')
docker compose @compose up -d --build --wait cdr-db
docker compose @compose build cdr-import
docker compose @compose run --rm --no-deps cdr-import preview --confirm-offline-admin-stopped
```

The preview validates the exact prior CDR schema, record values and
autoincrement high-water mark; it returns only a source SHA-256, record count
and high-water. Review the result and then use that exact source SHA-256:

```powershell
docker compose @compose run --rm --no-deps cdr-import import --confirm-offline-admin-stopped --confirm-pristine-target --expected-source-sha256 '<preview-source-sha256>'
```

The single transaction refuses an already selected runtime, any preexisting
target records, a changed cursor or sequence, or a prior import receipt.
It inserts original IDs, transactionally restarts the sequence above the old
high-water, verifies exact typed record counts/digests, and writes an
owner-controlled receipt bound to the runtime database identity. Do not
retry a rejected or disconnected import as if rollback were guaranteed;
inspect the pristine-target/receipt condition first. The source and database
must remain protected throughout. The supported offline copy is at most
64 MiB and fewer than 100,000 CDR rows (the cursor counts toward the
staging-validator bound). Larger archives require a separately reviewed
streaming importer.

The previous CSV cursor cannot be trusted on a new host or volume. The
import preserves the invalid/truncation counters, records a reset/rotation,
and resets the device/inode/position to the bounded initial replay policy.
The original digest prevents duplicate CDR history when part of the CSV is
replayed; normal retention again applies when the admin starts. The old
SQLite archive remains in the state volume unchanged. The runtime accepts
it only if the exact original protected file digest matches the import
receipt; otherwise startup refuses. Start only the admin for inspection:

```powershell
docker compose @compose up -d --wait admin
```

Review the historical counts/date filters and verify that the backend is
PostgreSQL before separately enabling any calling. The protected selection
marker binds the database identity; removing the marker or the old database
is not a rollback plan. Retain the prior independent encrypted backup.
Do not deploy a migrated production project until the encrypted physical recovery
drill, real Windows operational acceptance and carrier tests pass.

## Runtime behavior

Historical reporting continues to use the original read-only Asterisk
`Master.csv` source. Only complete records are ingested; invalid records
are counted, duplicate digests are ignored, rotation is recognized, and the
bounded UTC retention and record cap are enforced. Transactions serialize
ingestion through a locked cursor row; each report reads a consistent
snapshot. The existing authenticated historical reporting page, filters,
pagination, daily totals and CSV export use this same runtime, with a
PostgreSQL/SQLite storage label. Database failures return a generic HTTP 503,
not connection parameters or row values. The single ingestion worker retries
without falling back to a different database; the admin API can still serve
independent functions when an already-running archive database becomes
unavailable.

This is a single-writer/source deployment. Multiple engines pointing to the
same archive, external DB endpoints, automatic failover and unattended
credential rotation are not supported. The required Docker DB volume and its
data must be treated as confidential. The normal seven/eight-volume recovery helper **refuses** a selected PostgreSQL
CDR state. Explicit manual `-IncludePostgresCdr` recovery now includes the
physical PostgreSQL 17 volume and the state marker in one encrypted archive,
after a native clean-shutdown check. See [offline recovery](volume-recovery.md#optional-postgresql-cdr-cluster)
for exact scope and constraints. The separate isolated lab validates fresh
project restore, same database identity and the historical API. The opt-in scheduled offline wrapper uses the same native check and authenticated
archive scope, with separate retention. Online/logical/PITR backups, production
network/TLS and actual Windows operator acceptance remain open.
Portable configuration backups do not include historical CDRs.

## Validation

The dedicated GitHub runtime lab uses actual PostgreSQL, seeded synthetic
records, the restricted database role, concurrent cursor transactions,
SQLite parity, partial/duplicate/invalid records, retention, native API
authorization/export, database outage and restart. The image is included
in the existing image security matrix. Source tests cover the selection
marker, existing SQLite refusal, secret handling, backup refusal, and sanitized
API errors. The separate native offline import lab validates original source identity, no overwrite, preserved IDs/high-water, exact receipt, the authorized admin API and duplicate-free CSV replay. Production carrier traffic is never used.

## Online encrypted logical CDR snapshots (disposable Linux lab)

The optional overlay `compose.history-postgres-logical.yaml` implements a
CDR-only logical snapshot without stopping Asterisk or the admin API. It
briefly serializes against the historical CDR ingester using the same cursor
lock, copies the records, sequence high-water, cursor, installation UUID and
optional exact SQLite import receipt, then releases the lock before encrypting.
Lock or statement timeouts refuse the operation rather than returning partial
history. The current bounded format supports at most 100,000 rows and a 64 MiB
encrypted file; larger databases require the existing offline physical recovery.
No audio, live calls, voicemail, configuration, accounts, inbound messages,
database roles, credentials or point-in-time WAL recovery are included.

Use the existing dedicated PostgreSQL lab project only. Create a separate
protected Linux host directory writable by container UID 10001, with no other
writers, and set `PBX_CDR_LOGICAL_ARCHIVE_DIR` to its absolute path. Provision
a separate archive passphrase of 18–256 characters in a protected file readable
by that UID and set `PBX_CDR_LOGICAL_PASSPHRASE_FILE`. Never pass the secret
on the command line or commit it. The existing independent bootstrap password
is mounted only in the one-shot helper, not the admin app. The helper has a
read-only filesystem and state mount, no public ports or SIP network; the
archive directory is its only persistent writable mount. The helper requires
an already selected database and matching offline SQLite receipt if present.

Add the overlay to the same explicit Compose project:

```sh
export COMPOSE_FILE=compose.yaml:compose.history-postgres.yaml:compose.history-postgres-logical.yaml
docker compose run --rm -T --no-deps --build cdr-logical capture history.pbxcdr
docker compose run --rm -T --no-deps cdr-logical verify history.pbxcdr
```

The output includes only status, encrypted-file SHA-256, row count and sequence
high-water. The archive is authenticated with AES-256-GCM and a fresh
scrypt-derived key, published owner-only and never overwritten. Keep the
passphrase and encrypted copies separately; a verified archive is not a
complete disaster-recovery backup.

Restore is **offline for the admin** and must be into a freshly initialized
dedicated CDR PostgreSQL 17 database with no history, used sequence, cursor
activity or import receipt. First independently restore the corresponding PBX
state and CDR CSV volume from a reviewed backup; the state must already have
the original database UUID selection marker. Stop admin and Asterisk; do not
run this against an active production DB or discard an existing database.
Use the independently verified encrypted-file digest:

```sh
docker compose run --rm -T --no-deps cdr-logical restore history.pbxcdr \
  --confirm-admin-stopped --confirm-pristine-target \
  --expected-sha256 VERIFIED_ENCRYPTED_FILE_SHA256
```

The confirmations are operator assertions, not Docker-daemon checks. Restore
verifies state/receipt identity, preserves IDs and sequence high-water and
restores the exact cursor and original UUID in one transaction, then reads back
and compares all restored data before commit. Repeat restore into an already
used database is refused. Start admin only after success and verify historical
reporting and ingestion. The unchanged underlying CSV identity allows exact
cursor continuation; a replaced, copied, rotated or truncated CSV is handled
by the existing bounded replay policy (which may reintroduce retained/deleted
historical CSV rows or miss rows outside the replay window). This snapshot is
not synchronized with the other PBX volumes, cannot promise zero data loss,
and is not HA/PITR. Windows Docker Desktop ownership, operational scheduling,
off-host storage and production restore remain unverified.
