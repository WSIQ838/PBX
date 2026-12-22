# Offline PostgreSQL staging rehearsal

This is a development migration tool, **not a production PostgreSQL runtime
or HA configuration**. The central PBX continues to use SQLite. Do not point
Asterisk or the admin service at the staged schema, run this against a live
SQLite database, or promote these tables to a production database.

The rehearsal imports an owner-only, versioned, sanitized offline copy of
the control-plane `pbx.sqlite3` into real PostgreSQL typed tables in a new
`pbx_migration_stage` schema. SQLite DDL, indexes and triggers are preserved
as inert inventory metadata, not executed. Declared INTEGER, TEXT, REAL and
BLOB fields map to BIGINT, TEXT, DOUBLE PRECISION and BYTEA. Required fields
and primary keys are enforced; SQLite-specific unique/index/check/trigger
semantics and runtime SQL translation are not yet implemented. An unknown
table, unsupported value, future schema version or oversized source is
refused rather than silently dropped.

## Preparation

1. Use the existing [full-volume recovery procedure](volume-recovery.md) to verify
   an encrypted backup and restore it into an isolated, stopped destination.
   Use the resulting sanitized state database; do not copy a running
   SQLite database or ignore its WAL/journal. The source file and its parent
   directory must be owned by the Linux operator with modes 0600 and 0700
   respectively. No SQLite sidecar files may remain. The source is opened
   immutable and read-only. A change in observed file identity is refused.
2. The recovery policy revokes old sessions, login attempts, enrollment
   links, OIDC bindings, availability/branch grants, chat membership/history
   and personal SMS grants, and resets device claims and pending MFA.
   This tool requires those fields already sanitized; it does not mutate
   or sanitize the source. Historical CDR and inbox databases, recorded
   audio, voicemail, greetings and generated files are separate volumes
   and still require their own migration/recovery.
3. Install the existing backend Python dependencies and PostgreSQL client
   `psql` on a trusted Linux operator machine. Provision a separate, empty
   PostgreSQL database whose name starts with `pbx_migration_`, with a
   dedicated role and a server reachable only on loopback IPv4. Do not use a
   customer/production PostgreSQL database. The native lab uses PostgreSQL 17.
4. Use an owner-only `pgpass` file in an owner-only directory (mode 0600 file,
   0700 directory). Passwords must not appear in shell arguments or logs.
   Protect the local staging database, its backups, server logs and storage
   as sensitive: the durable configuration and account data contain
   credentials, password hashes and personal information. PostgreSQL server
   error/statement logs may contain input context. Keep access restricted and
   remove the isolated database through your approved data disposal procedure
   after the rehearsal. Do not upload the state or SQL to issue trackers.

## Run

Preview checks the recognized SQLite schema and types without connecting to
PostgreSQL:

```bash
python3 tools/postgres_stage.py \
  --source "$OFFLINE_STATE_COPY" --confirm-offline-copy preview
```

Stage requires explicit isolated-target confirmation. It never connects to
an arbitrary remote host, creates a database, overwrites a schema, or deletes
existing objects. The local PostgreSQL client streams the transaction without
writing a plaintext SQL export to disk:

```bash
python3 tools/postgres_stage.py \
  --source "$OFFLINE_STATE_COPY" --confirm-offline-copy stage \
  --database pbx_migration_rehearsal --user pbx_migration_operator \
  --port 5432 --passfile "$PGPASS_FILE" --confirm-isolated-target
```

Verify against the same offline source copy using a read-only transaction:

```bash
python3 tools/postgres_stage.py \
  --source "$OFFLINE_STATE_COPY" --confirm-offline-copy verify \
  --database pbx_migration_rehearsal --user pbx_migration_operator \
  --port 5432 --passfile "$PGPASS_FILE" --confirm-isolated-target
```

The importer checks source application/schema identity, quick-check integrity,
declared type compatibility and sanitized ephemeral tables. Before committing,
it independently checks PostgreSQL table count, column types/nullability,
full source schema inventory, per-table row counts and SHA-256 digests over
ordered canonical typed rows. Text and binary data are represented
unambiguously; floating point values are checked using their exact IEEE
binary representation. Duplicate rows are preserved in the digest. A
re-verification fails after a data or column change. No row values, SQL,
passwords, raw connection errors or digests are printed by the CLI.

A failed or disconnected invocation returns
`migration-refused-or-unconfirmed`. Do not assume that a disconnected client
proves rollback after COMMIT; inspect the isolated target and re-run the
read-only verification against the same source. A second stage attempt
refuses an existing schema. Successful output explicitly says
`runtime_compatible: false`.

The source/encoded row budget is 64 MiB and at most 100,000 rows. Larger
installations require a separately reviewed streaming migration. This is a
data and schema rehearsal, not replication, automatic failover, live
cutover, restoration of separate media volumes, or a replacement for testing
the actual PBX application against a supported PostgreSQL runtime.
