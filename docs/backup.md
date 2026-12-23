# Encrypted configuration backup

The local recovery-token administrator (not a named account) may export an encrypted portable configuration archive from **Encrypted backup**. The export contains the current saved draft, SIP and voicemail/conference credentials, named account password verifiers and MFA enrollment, the shared business directory, and custom WAV greetings. It does not contain the recovery token, host environment, generated or applied engine state, previous drafts, current sessions, voicemail messages, CDRs, audio recordings, audit history or logs.

Choose a unique long random passphrase or a strong multiword passphrase (18–256 characters), store it separately in your password manager and keep at least two protected offline copies. There is no passphrase recovery. Use a local trusted browser on the host; never send the archive or passphrase through chat, email, GitHub or an untrusted proxy. The archive is authenticated with AES-256-GCM and a per-archive random salt and nonce; the passphrase derives the key using scrypt (N=131072, r=8, p=1). The binary format starts with a versioned header. The file limit is 82 MiB; export/import use memory and are serialized.

## Restore procedure

1. Export and verify a backup of the current target before changing anything. Prefer a fresh disposable instance using a separate Compose project and isolated ports, not the operational engine.
2. Sign in to the target using its own local recovery token. Open **Encrypted backup**, select the archive and enter its passphrase. Confirm restoration.
3. The import validates encryption, payload, revision, credential presence, account links and greeting hashes before changing the saved draft. It replaces named account records and the shared directory (older archives without it restore an empty shared directory), revokes all named sessions, discards pending MFA enrollment, merges content-addressed greetings (subject to the library limit) and retains the old configuration as the previous draft. Prior account records and shared contacts are not retained by one-step draft rollback.
4. Check routes, permissions, account assignments, MFA, SIP passwords and PINs; verify you still have access to the local recovery token. Restored old credentials may need rotation. Recovery does not change the target token or network settings.
5. Generate the snapshot and restart the engine only when separately approved, in an idle maintenance window. Verify phone/client and carrier operation using the lab test plan.

Wrong passphrase, modified file, incompatible format, stale draft revision or invalid content are rejected. The application does not save the archive or passphrase in its database. Greeting files are content-addressed and a failed transaction may leave an unregistered orphan file; no such file is used by generated configuration.

This is **configuration recovery**, not full disaster recovery. Preserve all named volumes, host configuration, recovery token and service data separately using protected, consistent offline backups. For a separate encrypted offline archive of all PBX named volumes see [volume recovery](volume-recovery.md). Scheduled configuration archive automation is available via the optional overlay below; full-volume scheduling and real Windows restore drills remain open.

## API

The restore page authenticates and validates the archive before showing a count-only preview of source/target revisions, extensions, named accounts, shared contacts, greetings and combined greeting capacity. It does not write configuration, revoke sessions, expose secrets or apply the engine during preview. Confirm the verified scope; if the archive bytes or target draft revision changes the confirmation is rejected. This is portable configuration transfer only, not a complete control-plane database migration.

POST `/api/backup/preview` accepts the same JSON as restore and returns the count-only preview and SHA-256 `preview_digest`. The UI sends that digest on restore; existing script clients without a digest remain supported and still require the local recovery token, authenticated archive, and exact revision.

POST `/api/backup/export` takes JSON with `passphrase`; returns binary encrypted archive. POST `/api/backup/restore` takes JSON with `passphrase`, current `revision` and base64 `archive` and returns the new draft revision. Both use the local recovery bearer token, are no-store, and are recorded in the capped activity log without credentials. The restore request requires a bounded Content-Length. Do not expose these endpoints publicly.

## Scheduled configuration archives (optional)

Use a dedicated, protected archive directory outside the repository and a separate protected UTF-8 passphrase file (18–256 characters, no trailing newline required). Set host ACLs to allow only the intended administrator and admin container UID 10001 to access them. Preserve an offline copy of the passphrase separately. Never place it in the Compose environment, Git, logs or chat.

Set `PBX_BACKUP_DIR` and `PBX_BACKUP_PASSPHRASE_FILE` in the local lab environment, plus optional `PBX_BACKUP_INTERVAL_HOURS` (1–168, default 24) and `PBX_BACKUP_RETAIN` (2–90, default 14). In an approved lab maintenance window, append the backup overlay to your existing deployment flags, using its existing project and environment file. For the separate default UDP lab:

```powershell
docker compose -p pbx-lab --env-file .env.lab -f compose.yaml -f compose.backup.yaml up -d --build --wait admin
```

The scheduler runs inside the single admin process, sharing the same in-process backup lock as manual export/restore. It checks every minute and creates an archive immediately if none exists or the latest matching archive is due. It uses atomic publication, randomly suffixed names and deletes only excess scheduler-named regular files *after* a new archive is published. Unrelated manual backups and symlinks are not removed; use an empty dedicated destination. The recovery-token-only **Encrypted backup** page reports last successful archive, waiting/busy/error and retention. It does not show the secret or archive paths.

These are configuration-only archives; no Asterisk restart, live-volume archive, automatic restore, off-site replication, or disaster-recovery guarantee. Check disk space, copy archives to separate protected storage, and validate a restore to a fresh project before relying on this schedule. If the destination or secret is invalid, opt-in startup fails rather than silently proceeding without a backup. Windows permissions and scheduled restore acceptance remain untested.
