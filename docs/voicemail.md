# Visual voicemail preview

The mailbox editor includes an opt-in **web access** setting (disabled by default). Only a named extension user assigned to that exact phone may access its messages through My extension. Named administrators, operators and other extensions do not have a web playback route. The password/PIN remains private; the user's named-account session authorizes their own mailbox preview.

Generate the approved draft and apply it in the normal maintenance window. The engine reads the generated mailbox allowlist and every 20 seconds mirrors at most ten supported messages per enabled mailbox from the PBX voicemail Inbox/Old folders to a dedicated named volume. The admin container mounts that volume read-only and cannot access the original spool. Eligibility is limited to bounded 8 kHz mono PCM WAV files and matching Asterisk metadata. The API checks the saved draft's current mailbox opt-in, the mirror freshness (90 seconds), message membership, size and audio integrity. A disabled or removed mailbox is excluded and stale copies are removed by the engine worker; disabling the draft blocks API access immediately. A failed cleanup may leave inaccessible files until the next successful synchronization.

The mirror is not a backup and does not represent all voicemail. It is a bounded copy of private voice data; protect its volume and authorized administrators' Docker access. Original voicemail remains in the existing spool volume, unchanged. Use *97 to manage messages, change the greeting and delete originals. Preview does not mark a message read; the folder may reflect the last sync. Web deletion, voicemail-to-email, transcriptions and full historical playback are not implemented. Reassignment of an extension may expose its existing messages to the new assigned user; disable web access and explicitly archive/clear old mailbox contents before reassigning the extension.

## Deferred acceptance
- Leave a lab message, verify appearance and playback from its own named account, then check a different user cannot retrieve it.
- Verify the disabled setting and generated allowlist, stale-report behavior, deletion/move from the actual handset and post-restart synchronization.
- Verify that MIME/audio format and retention meet your organization's privacy requirements. Synthetic test WAVs, not live messages, are used in CI.
