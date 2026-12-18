# Internal call recordings (opt-in lab feature)

Recording is off by default. This deliberately narrow feature is not automatic recording, a compliance system, or proof of participant consent. Before enabling it, have the responsible administrator review the recording policy, applicable requirements, notice language, access and retention, and ensure both participants agree. Use only authorized internal lab calls. No live call has been recorded during development.

## Setup

1. Create at least two internal phone extensions with pickup group 0. Use trusted phones and confirm their identity. DND phones cannot use or receive the special recorded-call routes when that draft is applied.
2. In **Auto attendants → Greeting library**, upload or capture a clear spoken recording notice (8 kHz mono 16-bit PCM WAV, at most 60 seconds). Verify its content by previewing it. The system verifies audio format and identity, not whether it accurately conveys consent or the recording policy.
3. In **Call recordings**, select the approved phones and the notice. Enable the recording codes and configure the retention period (1–30 days, default seven) and maximum connected duration (60–1800 seconds, default 900). Save and generate the draft, then restart Asterisk in an approved maintenance window.
4. From one approved phone, dial *49 followed by another approved extension (e.g. *49101). The generated route checks for the private startup copy of the selected notice; Asterisk is configured to play it to both participants before connecting and to request a periodic recording beep every 15 seconds. These audible indicators must be verified with real devices before use. Recording is requested only for bridged audio, and the call is limited to the configured connected duration.
5. An ordinary call to the same extension is not recorded by this feature. Recorded routes ring the selected phone directly, without forwarding, pickup, voicemail fallback, parking or DTMF transfer privileges. Direct carrier, group, conference and redirected calls are not covered by internal recording codes. Queue recording has an independent opt-in described below. Normal extension service is unchanged.

## Optional caller-consented queue recording

In **Call recordings**, select the specific queues that may offer recording.
Approve every assigned agent in the same approved-phone list (no pickup
groups). Service-transfer options must be off for those queues; normal
internal calls are unchanged. Upload separate actual spoken notice audio
for each role. The caller notice should explain the recording purpose and
retention policy, how to choose an unrecorded call, and that pressing 1
agrees to recording. The agent notice should identify the approved
recording and be understandable before connection. Content and
participant/organization consent procedures must be reviewed and checked
in the target deployment, not inferred from a filename or synthetic audio.

The engine plays the entire caller notice before reading one digit. Only
successful playback and a successful read of 1 take the recording path.
Other digits, no response, and missing notices continue through the same
queue unrecorded (unless the caller has already hung up). For the
affirmative path the engine requests bridge-only MixMonitor and periodic
beeps, and plays the separate agent notice before bridging. The configured
queue recording duration covers queue waiting plus talk, not just talk;
it must exceed the configured maximum wait and may terminate a long call.
Recording stops before the ordinary queue fallback. No recording is
intended while the caller is taking the consent decision or after
leaving the queue. This must be verified with actual compatible devices,
notice failure checks, and source audio inspection before enabling it for
external calls.

Queue IDs use the fixed queue number and filtered engine unique ID, not
caller ID, and list as source "queue" and destination queue extension.
They use the same retention, authorization, playback, download and
deletion safeguards as internal recordings. The source fixtures use
synthetic audio and consent DTMF in an internal-only lab; they do not
establish real-world consent or regulatory compliance.

## Records and retention

The engine creates private in-progress files in the existing Asterisk spool. The MixMonitor completion command validates a filename derived from fixed validated extension numbers and Asterisk's filtered internal unique ID; it never accepts caller-supplied caller ID or shell input. Only completed, supported mono PCM WAV audio is finalized. Records with no bridged audio, unsupported audio or incomplete files are not published. An independently synchronized, read-only copy and bounded manifest reside in the existing voice-preview volume; the admin container has no direct spool access.

In **Call recordings**, administrators (including the local recovery administrator) can list, preview and download retained completed audio and metadata. Operations monitors and extension users cannot read recordings or list the archive. Each successful playback or WAV export is attributed to the actor in the bounded audit log. Browser playback copies and any independently saved audio remain sensitive; no end-to-end encryption or tamper-resistant audit is implied. Protect the host, volume access and backups.

The applied engine policy removes completed source records older than the selected retention period and removes oldest recognized valid completed files when the cap of 100 records or 256 MiB is reached. The mirror removes corresponding copies. Abandoned partial recording files are removed after a 24-hour grace period; they are never offered in the portal. Disk usage can temporarily exceed the archive cap (for example, in-progress recordings, copy overhead, or failed cleanup). This is not a hard filesystem quota, legal hold, certified retention or guaranteed recording service. Watch disk usage; disable recorded-call codes and investigate any error. Retention changes take effect when the engine restarts; disabling new calls does not exempt existing recordings from expiry. Backups can contain recordings beyond their current retention period; manage separate backup retention accordingly.

The configuration archive contains policy and notice assets, not recorded calls. Offline full-volume recovery includes the original recording archive; restored preview manifests are invalidated until the engine rebuilds them.

## Optional completed-record deletion

Manual deletion is disabled by default, independently of the recorded-call dial
codes. An administrator may enable it in the recording policy, generate and
apply the snapshot, and explicitly confirm deletion of an individual completed
recording. The API verifies a fresh applied policy and the retained mirror's
integrity, and submits a short-lived request bound to the engine boot and
snapshot. The private retention worker checks the exact ID, size and SHA-256
digest of both original and mirrored WAVs before deleting the completed file.
It refreshes the manifest and confirms that both copies are absent before
reporting a verified receipt. In-progress audio is never targeted. A changed
file, stale policy, expired request or storage failure is not a verified
deletion. Submission is attributed in the local audit log.

This is ordinary file removal, not forensic erasure. Existing backups,
downloaded copies, browser copies or other exports are not modified. Do not
enable manual deletion when retention or a legal hold requires preservation.
Recovery invalidates transient request/receipt state. Synthetic source/API tests and
the [disposable Docker fixture](https://github.com/WSIQ838/PBX/actions/runs/50220479475) successfully verified export, selected-file deletion and preservation of another synthetic recording; real calls and operational
retention acceptance remain separate.

## Deferred approval and acceptance

- Confirm the notice is audible to both endpoints, periodic beep behavior, permission/consent, recordings only for explicitly dialed approved calls, correct participant audio, and no media capture prior to bridge, afterward, or on rejected/no-answer calls.
- Verify that a nonmember or a DND/pickup-group phone cannot use the recorded dial route; confirm no direct carrier/transfer recording, unapproved queue recording, or recording after declining consent.
- Check duration limit, completion following either party hangup, disk use, age/quota cleanup and authenticated playback/audit. Check behavior on reboot or abrupt interruption. The [disposable native SIP lab](https://github.com/WSIQ838/PBX/actions/runs/50222430420) exercised a real MixMonitor engine call with synthetic PCMU audio, finalization and authenticated mirrored WAV. Ordinary and group test calls were unrecorded. Hardware media, a genuine spoken consent notice, notice/beep behavior and legal acceptance are not established.
- Synthetic source/API tests and Docker CI validate configuration, audio format, finalizer/mirror, access control and isolated archive recovery. They do not establish real-call or legal compliance.

References: [Asterisk MixMonitor](https://docs.asterisk.org/Latest_API/API_Documentation/Dialplan_Applications/MixMonitor/), [Dial](https://docs.asterisk.org/Asterisk_21_Documentation/API_Documentation/Dialplan_Applications/Dial/).
