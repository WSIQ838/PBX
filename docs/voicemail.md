# Visual voicemail preview

The mailbox editor includes an opt-in **web access** setting (disabled by default). Only a named extension user assigned to that exact phone may access its messages through My extension. Named administrators, operators and other extensions do not have a web playback route. The password/PIN remains private; the user's named-account session authorizes their own mailbox preview.

Generate the approved draft and apply it in the normal maintenance window. The engine reads the generated mailbox allowlist and every 20 seconds mirrors at most ten supported messages per enabled mailbox from the PBX voicemail Inbox/Old folders to a dedicated named volume. The admin container mounts that volume read-only and cannot access the original spool. Eligibility is limited to bounded 8 kHz mono PCM WAV files and matching Asterisk metadata. The API checks the saved draft's current mailbox opt-in, the mirror freshness (90 seconds), message membership, size and audio integrity. A disabled or removed mailbox is excluded and stale copies are removed by the engine worker; disabling the draft blocks API access immediately. A failed cleanup may leave inaccessible files until the next successful synchronization.

The mirror is not a backup and does not represent all voicemail. It is a bounded copy of private voice data; protect its volume and authorized administrators' Docker access. Original voicemail remains in the existing spool volume, unchanged. Use *97 to manage messages, change the greeting and delete originals. Preview does not mark a message read; the folder may reflect the last sync. Optional email notifications are described in [voicemail email](voicemail-email.md). Web deletion, transcriptions and full historical playback are not implemented. Reassignment of an extension may expose its existing messages to the new assigned user; disable web access and explicitly archive/clear old mailbox contents before reassigning the extension.

## Deferred acceptance
The dedicated no-trunk native SIP CI scenario now deposits non-speech RTP via a real internal call, waits for the normal mirror, checks the owner WAV and denies another mailbox, then requests native read/unread/delete with verified receipts. CI evidence is pending. No physical phone or real voice recordings are used.

- Leave a lab message, verify appearance and playback from its own named account, then check a different user cannot retrieve it.
- Verify the disabled setting and generated allowlist, stale-report behavior, deletion/move from the actual handset and post-restart synchronization.
- Verify that MIME/audio format and retention meet your organization's privacy requirements. Synthetic test WAVs, not live messages, are used in CI.

## Optional own-mailbox read/unread/delete controls

Enable **Allow assigned user to mark messages read/unread and delete** in addition to web access on a mailbox. Generate and apply the current configuration. The assigned named extension user can then move a supported INBOX message to Old (mark read), move Old back to INBOX (mark unread), or explicitly confirm permanent deletion. The controls only appear for a fresh engine, matching draft/generated/startup snapshot and a mirrored message with a valid native Asterisk message ID. Legacy or unsupported messages remain available via the phone's *97 PIN-protected menu.

The admin API has no access to the original spool. Its boot/snapshot-bound request contains the user's assigned extension and opaque preview hash. The engine validates the fresh mirror, re-hashes original metadata and WAV, rejects duplicate/malformed native message IDs and invokes the native Asterisk `voicemail move` or `voicemail remove` CLI action. A recognized engine result confirms the operation; the normal mirror worker updates the web list within approximately 20 seconds. Never assume an unverified result means nothing changed; refresh before retrying. Deletion is not recoverable through the web interface. Protect backups and apply an appropriate retention policy.

Operations are audited by actor and mailbox, limited to the assigned mailbox and expire within 30 seconds; no arbitrary CLI, cross-mailbox forwarding, spool-file edits by the API or management port is exposed. The Docker fixture exercises native move/removal on a synthetic message only; real voicemail acceptance remains deferred.
