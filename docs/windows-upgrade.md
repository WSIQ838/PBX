# Controlled Windows base-stack upgrade

For an **existing base two-service, seven-volume** PBX on local Windows Docker Desktop, the
`update.ps1` helper builds and recreates the admin and Asterisk services from
an explicitly reviewed, already checked-out clean Git commit. It never pulls,
resets Git, deletes data volumes, changes .env, generates a new configuration,
applies a pending draft, changes firewall or carrier settings, or automatically
rolls back.

Before any upgrade:

1. Review the exact source commit and release evidence. Do not install a
   development PR solely because its containers build.
2. Preserve the private .env and TLS materials separately and make a verified,
   recoverable backup of **all existing PBX volumes**. Use the offline recovery
   procedure for v0.2; for older layouts, use a separately verified legacy
   backup/restore plan before upgrading. The `-BackupVerified` switch is the
   operator's attestation. Independently authenticate and restore-test the
   encrypted `.pbxvolume` archive before recording its exact SHA-256.
   Use a protected ordinary file on a local fixed drive, not a network
   share or reparse point. The helper checks that exact byte hash and
   archive header/size, not the passphrase, authenticated contents or
   success of the prior recovery drill.
3. Stop new inbound/outbound calls and verify no active or parked calls. Plan an
   approved outage and keep traffic blocked until acceptance is complete.
4. Fast-forward to the specifically reviewed source separately. Inspect
   `git status`, confirm the branch and copy its exact 40-character commit.

From the existing C:\PBX checkout, with an independently reviewed commit:

```powershell
# Use the independently reviewed values, not arbitrary values from a new build.
$commit = 'REVIEWED_40_CHARACTER_COMMIT'
$backup = 'D:\ProtectedBackups\reviewed.pbxvolume'
$backupSha = 'REVIEWED_64_CHARACTER_ARCHIVE_SHA256'
.\update.ps1 -ExpectedCommit $commit -Project pbx -BackupVerified -MaintenanceWindow `
    -BackupArchive $backup -BackupArchiveSHA256 $backupSha -WhatIf
```

The preview verifies the running healthy local base project, exact seven
named volumes and read/write mounts, checked-out commit, archive bytes and
zero active calls. It prints the old container/image identities and start
times, archive digest and a plan SHA-256; it does not build or recreate
anything. Review this evidence and the exact source/backup before proceeding.
For an explicitly approved real upgrade, reuse the same reviewed values,
omit `-WhatIf`, add `-ReviewedPlanSHA256` with the exact printed plan hash,
and confirm the prompt. A changed plan requires a new preview. The preview
hash covers the private environment and resolved Compose config without
printing either, but is not a signature or an image security attestation.

Build failure does not recreate the running containers. After a successful
build the helper repeats checks for the commit, worktree, project, Windows host-port preflight, idle engine
and the reviewed archive, resolved config, existing containers and exact volume
layout before invoking Compose with `--no-build --pull never`. It captures
both newly built local image IDs and checks that the healthy resulting
containers use those image IDs and the same required mounts. The build is
not an immutable pre-approved release artifact; actual release image
evidence is a separate gate.
The helper preserves the existing project volumes, waits for container
readiness, and explicitly requires follow-up health, deployment snapshot and
call acceptance checks. Container readiness is not proof of call service.
The checks are not an atomic ingress lock: a new call may race recreation.
The operator must independently stop new calls.

The helper refuses legacy/foreign volume layouts, overlays, extra services, a stopped/unknown engine,
remote Docker contexts, missing .env or dirty checkouts. For TLS, WebRTC,
messaging, backup and other overlays, use the separately reviewed matching
Compose commands and manual recovery runbook. No Windows production upgrade
was executed in development. The archive may be large; hashing is repeated
before recreation. Do not run concurrent Docker or configuration maintenance.
Preserve the prior image/source and independently verified full backup;
rollback remains manual from a clean isolated restore, not reuse of older
code against a migrated database. The [Windows CI workflow](https://github.com/WSIQ838/PBX/actions/runs/50222430573) passed PowerShell syntax and refusal-policy tests;
target host behavior and recovery remain acceptance gates.

## Core SQLite schema compatibility

Starting with the versioned core migration, the PBX state database records
its application identity and core schema version. The previously
unversioned PBX layout (version zero) is upgraded in a single SQLite writer
transaction: preserve the current/previous configuration, audit history,
greetings and calendar identity while adding any missing legacy audit
columns. The schema version is stamped only after required tables, state
row and configuration validation succeed. Reopening the same version does
not recreate missing state or silently reset the database.

A newer-than-supported schema, foreign application identity, unrecognized
nonempty database or invalid saved configuration stops startup rather than
attempting a downgrade or destructive repair. Full-volume restore also
refuses unsupported future/foreign database identity before revoking restored
sessions. Keep the pre-upgrade full-volume encrypted backup and exact prior
image/source available; never edit these PRAGMAs or overwrite the original
database to force startup. Older historical PBX releases predating the guard
cannot retroactively enforce it: use the tested backup/restore procedure for
rollback rather than aiming an older executable at newer state.

This version identifies the core SQLite schema. Feature modules still use
their existing feature-specific idempotent tables/migrations. It does not
implement a PostgreSQL runtime, multi-writer failover or replication.
