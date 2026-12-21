# Controlled Windows base-stack upgrade

For an **existing base two-service** PBX on local Windows Docker Desktop, the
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
   operator's attestation, not an archive-integrity or restore test.
3. Stop new inbound/outbound calls and verify no active or parked calls. Plan an
   approved outage and keep traffic blocked until acceptance is complete.
4. Fast-forward to the specifically reviewed source separately. Inspect
   `git status`, confirm the branch and copy its exact 40-character commit.

From the existing C:\PBX checkout, with an independently reviewed commit:

```powershell
.\update.ps1 -ExpectedCommit (git rev-parse HEAD) -Project pbx -BackupVerified -MaintenanceWindow -WhatIf
```

The preview verifies the running local base project, checked-out commit and
zero active calls; it does not build or recreate anything. For a real approved
upgrade supply the reviewed commit value explicitly (not merely a new,
unreviewed current revision), omit `-WhatIf` and confirm the prompt.

Build failure does not recreate the running containers. After a successful
build the helper repeats checks for the commit, worktree, project, Windows host-port preflight, idle engine
and environment file identity before invoking Compose with `--no-build`.
The helper preserves the existing project volumes, waits for container
readiness, and explicitly requires follow-up health, deployment snapshot and
call acceptance checks. Container readiness is not proof of call service.
The checks are not an atomic ingress lock: a new call may race recreation.
The operator must independently stop new calls.

The helper refuses overlays, extra services, a stopped/unknown engine,
remote Docker contexts, missing .env or dirty checkouts. For TLS, WebRTC,
messaging, backup and other overlays, use the separately reviewed matching
Compose commands and manual recovery runbook. No Windows production upgrade
was executed in development. The [Windows CI workflow](https://github.com/WSIQ838/PBX/actions/runs/50222430573) passed PowerShell syntax and refusal-policy tests;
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
