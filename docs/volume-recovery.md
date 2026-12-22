# Offline encrypted volume recovery

This helper is separate from normal PBX operation. By default it archives the seven core v0.2 named volumes (state, generated, Asterisk data/spool, CDR, telemetry and voice preview) while the source is offline. It includes sensitive SIP/provider credentials, named account verifiers, original voicemail, finalized internal recordings and call records, and old generated snapshots. The optional eighth inbound-message volume requires explicit inclusion as described below. Host environment settings, TLS private keys, firewall/router configuration, source repository and carrier account state are **not** included; protect those separately. The configuration-only portable backup is another independent recovery choice.

The archive is a streaming AES-256-GCM encrypted tar with scrypt-derived key, random salt/nonce and authenticated header. No temporary plaintext archive is written. Passphrase is typed into the recovery container interactively (not passed via environment or arguments). Use a long unique random passphrase, store it separately, and retain secure offline copies. There is no password recovery. Size limit is 50 GiB; unsupported unsafe/special-file links and invalid archives fail rather than silently omit data.

The optional [PostgreSQL CDR runtime](postgres-cdr-runtime.md) stores call history in a separate database volume. The default scope refuses a selected PostgreSQL marker rather than silently omitting history; the explicit manual PostgreSQL option includes the database in the same authenticated archive.

## Backup on Windows

1. Confirm Docker Linux containers are running, all seven v0.2 volumes exist, and the active Compose project name. Upgrade legacy layouts separately; this helper will refuse a missing volume.
2. Choose an existing protected backup directory outside Git, with sufficient free space. Confirm an approved maintenance window with no active or parked calls. Explicitly stop the correct source project using its normal compose files; the helper will not stop it.
3. From the repository:

```powershell
.\recovery.ps1 -Mode backup -Project pbx -Directory 'C:\PBX-Backups' -Archive 'pbx-offline.pbxvolume' -ConfirmOffline
```

Supply and confirm the passphrase. The script rejects active containers mounting any of the source volumes and refuses to overwrite an archive. Do not start the source while backup runs. No Docker socket or network is mounted in the archive helper. Source volumes are read-only. Restart the original project separately after completion, when appropriate.

## Restore to an entirely new project

Never restore into a running PBX or overwrite an existing volume. Use a new project on a separate test host or avoid all SIP/RTP/HTTP subnet and port conflicts. The script refuses the default project, existing target volumes and target containers; the recovery container independently checks that all seven writable mount points are empty.

```powershell
.\recovery.ps1 -Mode restore -Project pbx-recovery -Directory 'C:\PBX-Backups' -Archive 'pbx-offline.pbxvolume' -ConfirmOffline
```

The archive authentication is checked in a full first pass before extraction. A second authenticated pass checks the exact volume scope and required files before any extraction. A third pass safely extracts bounded validated paths into fresh volumes and preserves required numeric ownership/permissions. Restored SQLite state is checked; web sessions, pending MFA setup and phone enrollment tokens are revoked, and derived telemetry/voice-preview manifests are cleared. The original voicemail, recording archive and CDR spool data are preserved. A failed restore may leave a partially populated **new** project; never start it, never reuse it for another restore, and explicitly review before deleting its volumes.

Prepare a private env file for the new project with a fresh independent recovery token, compatible network/security mode and separate certificates if needed. Do not automatically register restored carrier trunks; start the admin only, review/restage routes and credentials, generate a fresh snapshot, and start Asterisk only in an approved isolated lab. Recovery of production DIDs, firewall rules, provider credentials and E911 requires the carrier and deployment acceptance plan.

Local tests cover archive round-trip, symlink handling, wrong passphrase, tampering and fresh-target checks. CI attempts an offline recovery drill with disposable Docker volumes; real Windows ACL and volume restoration, scheduled retention and formal disaster recovery acceptance remain open.

## Optional inbound-message history recovery

If the inbound receiver has been initialized, include its separate
`inbound-messages` volume explicitly. Stop **all** containers using it,
including the optional inbound receiver and admin, together with the seven
core volumes. The eighth volume must contain only an intact offline
`messages.sqlite3` with the known inbox schema; sidecars, foreign layouts
and symlinks are refused. No attachment retrieval or carrier credentials are
added by this option.

Use matching scope for backup and restore:

```powershell
.\recovery.ps1 -Mode backup -Project pbx -Directory 'C:\PBX-Backups' -Archive 'pbx-inbox.pbxvolume' -ConfirmOffline -IncludeInbox
.\recovery.ps1 -Mode restore -Project pbx-inbox-recovery -Directory 'C:\PBX-Backups' -Archive 'pbx-inbox.pbxvolume' -ConfirmOffline -IncludeInbox
```

Existing seven-volume archives remain compatible; an eight-volume archive
cannot be restored with the seven-volume command or vice versa. A mismatch
is refused before extracting into target volumes. Restored message history
contains private content and must be protected like the core archive. Review
assignments, recipient/sender policy and newly provisioned webhook secrets
before separately enabling the receiver in the restored project. Normal
receiver retention applies at its next startup; restoring historical rows
does not resend messages.

## Optional noninteractive, schedulable offline archives

The manual interactive recovery commands above remain unchanged. A separate
`scheduled-recovery.ps1` helper supports operator-scheduled **offline** full-volume
archives. The operator must establish a reviewed maintenance procedure
that stops all containers using the selected seven or eight source volumes and keeps them
offline throughout the backup. This script never stops, starts, updates,
restores or removes any PBX container or volume.

Prepare a dedicated existing protected archive directory on a local Windows
drive, outside the repository. Separately prepare an ACL-protected text
file containing a long unique archive passphrase (18–256 characters, UTF-8,
one line). Store the passphrase outside both the repository and archive
directory and retain an independent secure copy. The path is mounted read-only
into a network-disabled one-shot container. No passphrase is passed in
environment variables or command arguments.

From the exact reviewed clean Git checkout, after independently stopping
and verifying the source, use the following pattern (replace the commit SHA
with the reviewed commit from Git):

```powershell
.\scheduled-recovery.ps1 -ExpectedCommit '<reviewed-40-character-commit>' -Project pbx -Directory 'C:\PBX-Volume-Archives' -PassphraseFile 'C:\PBX-Secrets\volume-passphrase.txt' -ConfirmOffline
```

Add `-IncludeInbox` to the scheduled command for an eight-volume archive. These use a separate `scheduled8-` filename/retention namespace, preserving seven-volume archives independently. The optional `-IncludePostgresCdr` switch also supports selected, cleanly stopped PostgreSQL 17 clusters: `scheduledpg8-` (core and PostgreSQL), or `scheduledpg9-` (core, inbox and PostgreSQL). The checker runs before the archive and the control-file digest must remain unchanged; authenticated retention never crosses scope. The same reviewed checkout/volume validation and offline-only requirements apply.

The default retains every archive. Add `-Retain 14` only if the protected
dedicated directory is intended for automated pruning. Retention supports
0 (disabled) or 2–90. The helper checks source Compose volume labels,
active mounts and reviewed revision before building and immediately before
running the one-shot archive. It does not hold a Docker daemon lock across
the archive, so operators and other automation must not start any source
containers during the window. It refuses a remote Docker context. Do not
use it as a live-volume snapshot.

The encrypted archive is staged privately, fully authenticated and checked
for the selected volume entries and required SQLite files, then published by an
exclusive same-filesystem hard link. The archive filesystem must support
hard links and file locking through Docker Desktop. If it does not, the
helper fails without replacing an existing archive; use the original manual
backup procedure. A crash may leave a hidden temporary staging directory.
Review it manually while the worker is stopped. Retention preserves the
newly verified archive and newest configured prior matching project archives,
deletes only older matching regular archives that authenticate with the
current passphrase and remain unchanged during verification, and retains
corrupt, inaccessible, changed or differently encrypted archives. Keep an
independent off-host backup. Authentication/readback is not a fresh-host
restore drill.

For scheduling, configure Windows Task Scheduler yourself under an account
that can access the local Docker Desktop engine and protected files. Run
the reviewed script with absolute file paths, a specific maintenance time,
and the explicit `-ConfirmOffline` option. Do not use SYSTEM implicitly;
Docker Desktop access and Windows ACLs depend on the actual host. Set the
task to not start another instance, monitor nonzero exits, and ensure the
approved manual or separately reviewed maintenance process keeps all
source volumes offline. No Task Scheduler registration or live-host change
has been performed. Windows runtime, protected-file ACLs, filesystem
compatibility, duration and actual off-host restoration still need
acceptance. Restore continues to use the existing interactive fresh-project
procedure.

## Optional PostgreSQL CDR cluster

This is an **offline physical PostgreSQL 17** recovery option, not an online
backup, point-in-time recovery or a general PostgreSQL migration utility.
It adds the named `cdr-postgres-data` volume to the seven core volumes (eight
total, or nine with the separate `-IncludeInbox` option). It preserves the
cluster, its runtime identity, existing import receipt, sequence/cursor, role
verifiers and historical records. Keep the original independent app and
bootstrap password files securely outside the archive; without the matching
credentials the restored administrator may be unable to access the database.

Before backup, verify the selected historical reporting API against the expected
database, stop the admin, engine, any inbox receiver and PostgreSQL gracefully
in an approved idle maintenance window, and keep all source volumes offline
through completion. Use the same recorded PostgreSQL 17 image/version and
platform (including matching numeric postgres UID/GID) for source, checker and
restore. Do not upgrade database major versions using this physical archive.

```powershell
.\recovery.ps1 -Mode backup -Project pbx -Directory 'C:\PBX-Backups' -Archive 'pbx-postgres-offline.pbxvolume' -ConfirmOffline -IncludePostgresCdr
```

The wrapper refuses active mounts and runs a separate network-disabled,
read-only native `pg_controldata` check. The archive helper validates its control
file digest before and after backup; unsupported versions, active/standby/recovery
markers, custom tablespaces, links and unexpected archive scope are rejected.
Archive authentication and exact scope verification run before a successful
return. No PostgreSQL password or archive passphrase is exposed in command
arguments. The explicit stopped-source requirement still applies: do not
start services or mutate volumes concurrently.

Restore into an unused project, with all selected fresh volumes and the same
scope as the original backup:

```powershell
.\recovery.ps1 -Mode restore -Project pbx-pg-recovery -Directory 'C:\PBX-Backups' -Archive 'pbx-postgres-offline.pbxvolume' -ConfirmOffline -IncludePostgresCdr
```

Append `-IncludeInbox` to both commands only if the original selected that
volume. The restore independently verifies AES-GCM authentication and archive
scope before extraction, checks the physical layout and runs the native
clean-shutdown checker again. If any step fails, **do not start** the partial
target or delete the source. On a separate test host (or with fully isolated
ports/subnets), restore the matching protected database credentials and
environment separately; start only the PostgreSQL and admin runtime overlay
first, verify expected database identity and historical records, then conduct
the approved telephony recovery drill. Never start a recovered engine against
live trunks until routing and permissions are reviewed. The ordinary seven-
or eight-volume archive and default scheduled scope continue to refuse selected
PostgreSQL state. Explicit scheduled `-IncludePostgresCdr` requires the same native
clean-shutdown check, separate passphrase file and scope-specific verified retention;
it does not automatically stop any service. Online/logical/PITR recovery, new-major
migration and production HA are not provided by this option.
