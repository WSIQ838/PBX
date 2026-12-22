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
explicit. Selecting PostgreSQL refuses any existing SQLite archive or SQLite
sidecar. After successful PostgreSQL initialization, a protected marker in
the state volume binds the selected database instance identity and prevents a silent return to SQLite or an accidental switch to a newly initialized database. Disabling historical
reporting does not delete either archive. Do not delete the marker or volume
to bypass the guard. A migration and rollback procedure for installed SQLite
archives remains separate work. Do not run this overlay on an existing
production project.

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
data must be treated as confidential. The normal seven/eight-volume recovery
helper **refuses** a selected PostgreSQL CDR state so that it cannot claim
to back up an archive it does not contain. A tested encrypted logical
PostgreSQL backup/restore, full offline SQLite-to-runtime import, production
network/TLS, and actual Windows operator acceptance are still required.
Portable configuration backups do not include historical CDRs.

## Validation

The dedicated GitHub runtime lab uses actual PostgreSQL, seeded synthetic
records, the restricted database role, concurrent cursor transactions,
SQLite parity, partial/duplicate/invalid records, retention, native API
authorization/export, database outage and restart. The image is included
in the existing image security matrix. Source tests cover the selection
marker, existing SQLite refusal, secret handling, backup refusal, and sanitized
API errors. Production carrier traffic is never used.
