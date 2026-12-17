# Encrypted configuration backup

The local recovery-token administrator (not a named account) may export an encrypted portable configuration archive from **Encrypted backup**. The export contains the current saved draft, SIP and voicemail/conference credentials, named account password verifiers and MFA enrollment, and custom WAV greetings. It does not contain the recovery token, host environment, generated or applied engine state, previous drafts, current sessions, voicemail messages, CDRs, audio recordings, audit history or logs.

Choose a unique long random passphrase or a strong multiword passphrase (18–256 characters), store it separately in your password manager and keep at least two protected offline copies. There is no passphrase recovery. Use a local trusted browser on the host; never send the archive or passphrase through chat, email, GitHub or an untrusted proxy. The archive is authenticated with AES-256-GCM and a per-archive random salt and nonce; the passphrase derives the key using scrypt (N=131072, r=8, p=1). The binary format starts with a versioned header. The file limit is 82 MiB; export/import use memory and are serialized.

## Restore procedure

1. Export and verify a backup of the current target before changing anything. Prefer a fresh disposable instance using a separate Compose project and isolated ports, not the operational engine.
2. Sign in to the target using its own local recovery token. Open **Encrypted backup**, select the archive and enter its passphrase. Confirm restoration.
3. The import validates encryption, payload, revision, credential presence, account links and greeting hashes before changing the saved draft. It replaces named account records, revokes all named sessions, discards pending MFA enrollment, merges content-addressed greetings (subject to the library limit) and retains the old configuration as the previous draft. Prior account records are not retained by one-step draft rollback.
4. Check routes, permissions, account assignments, MFA, SIP passwords and PINs; verify you still have access to the local recovery token. Restored old credentials may need rotation. Recovery does not change the target token or network settings.
5. Generate the snapshot and restart the engine only when separately approved, in an idle maintenance window. Verify phone/client and carrier operation using the lab test plan.

Wrong passphrase, modified file, incompatible format, stale draft revision or invalid content are rejected. The application does not save the archive or passphrase in its database. Greeting files are content-addressed and a failed transaction may leave an unregistered orphan file; no such file is used by generated configuration.

This is **configuration recovery**, not full disaster recovery. Preserve all named volumes, host configuration, recovery token and service data separately using protected, consistent offline backups. For a separate encrypted offline archive of all PBX named volumes see [volume recovery](docs/volume-recovery.md). Scheduled backup automation, retention and real Windows restore drills remain future work.

## API

POST `/api/backup/export` takes JSON with `passphrase`; returns binary encrypted archive. POST `/api/backup/restore` takes JSON with `passphrase`, current `revision` and base64 `archive` and returns the new draft revision. Both use the local recovery bearer token, are no-store, and are recorded in the capped activity log without credentials. The restore request requires a bounded Content-Length. Do not expose these endpoints publicly.
