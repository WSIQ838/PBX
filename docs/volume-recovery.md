# Offline encrypted volume recovery

This helper is separate from normal PBX operation. It archives the seven actual v0.2 named volumes (state, generated, Asterisk data/spool, CDR, telemetry and voice preview) while the source is offline. It includes sensitive SIP/provider credentials, named account verifiers, original voicemail, finalized internal recordings and call records, and old generated snapshots. Host environment settings, TLS private keys, firewall/router configuration, source repository and carrier account state are **not** included; protect those separately. The configuration-only portable backup is another independent recovery choice.

The archive is a streaming AES-256-GCM encrypted tar with scrypt-derived key, random salt/nonce and authenticated header. No temporary plaintext archive is written. Passphrase is typed into the recovery container interactively (not passed via environment or arguments). Use a long unique random passphrase, store it separately, and retain secure offline copies. There is no password recovery. Size limit is 50 GiB; unsupported unsafe/special-file links and invalid archives fail rather than silently omit data.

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

The archive authentication is checked in a full first pass before extraction. A second authenticated pass safely extracts bounded validated paths into fresh volumes and preserves required numeric ownership/permissions. Restored SQLite state is checked; web sessions, pending MFA setup and phone enrollment tokens are revoked, and derived telemetry/voice-preview manifests are cleared. The original voicemail, recording archive and CDR spool data are preserved. A failed restore may leave a partially populated **new** project; never start it, never reuse it for another restore, and explicitly review before deleting its volumes.

Prepare a private env file for the new project with a fresh independent recovery token, compatible network/security mode and separate certificates if needed. Do not automatically register restored carrier trunks; start the admin only, review/restage routes and credentials, generate a fresh snapshot, and start Asterisk only in an approved isolated lab. Recovery of production DIDs, firewall rules, provider credentials and E911 requires the carrier and deployment acceptance plan.

Local tests cover archive round-trip, symlink handling, wrong passphrase, tampering and fresh-target checks. CI attempts an offline recovery drill with disposable Docker volumes; real Windows ACL and volume restoration, scheduled retention and formal disaster recovery acceptance remain open.
