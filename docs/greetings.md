# Auto-attendant greeting management

Sign in locally as an administrator and open **Auto attendants**. Upload a mono 8 kHz 16-bit PCM WAV (up to 60 seconds, maximum 60 unique library assets), or choose **Record greeting**. A compatible local browser requests microphone access; the microphone stream stays in the browser until you deliberately upload the resulting WAV. Stop manually or wait for the automatic stop (59 seconds); browser audio decoding and offline resampling produce a bounded 8 kHz mono 16-bit WAV. Preview with the audio control, enter a greeting name, then upload. If microphone capture/decoding is unavailable or permission denied, use a compatible WAV. Leaving or rebuilding the page cancels recording and releases microphone access.

The server canonicalizes and content-addresses the uploaded WAV, with duplicate audio stored once. The library offers authenticated previews and audited removal. A greeting cannot be deleted if referenced by the saved draft or previous draft recovery point. Reassign the IVR to a different prompt, save, verify the recovery point and only then remove the unused greeting. Current/previous generated snapshots separately retain copied audio; deleting a library item does not modify those snapshots or change running calls. A rare filesystem cleanup error can leave an unregistered orphan; it is not returned as a playable library entry. Restored encrypted backups may reintroduce old greetings.

No background capture, automatic upload, call recordings or voicemail recording access are included in the greeting library. Browser microphone support, audible quality and live IVR prompt playback require later interactive validation.

## Text-to-speech preview

In the greeting library, type a short plain-text script and choose a local
English (US), English (UK), or Spanish synthetic voice. Select **Generate
speech preview**, listen, give the greeting a name, and explicitly upload
only when satisfied. Text is limited to 400 characters and 75 words; markup
and synthesis command syntax are rejected. The local eSpeak NG process reads
plain text via stdin, has fixed options and a bounded runtime; audio is
converted to the same mono 8 kHz PCM format and rejected if longer than
60 seconds. Only administrators can generate previews. The audit event
records the actor and voice, not the script; the returned WAV is uncached and
is not stored in the greeting library until uploaded. No cloud API, API key,
voice cloning or external transmission is used. Voices are intentionally
basic synthetic speech, not natural human voices. Verify pronunciation and
especially any recording notice before deployment.

The admin image includes Alpine's eSpeak NG package. Review its
[upstream license and distribution materials](https://github.com/espeak-ng/espeak-ng)
before redistributing built images; the implementation uses it as a separate
local process. PCM conversion uses a bounded signed-16 sample interval averaging routine, without a deprecated audio module or external codec process.
Source/API checks and the [isolated Docker voice-generation step](https://github.com/WSIQ838/PBX/actions/runs/50221780533) passed WAV format and nonempty-sample checks for all three voices without a live call. Browser preview and actual
handset intelligibility remain acceptance items.

## Deferred tests
- Deny microphone permission, retry and capture a short greeting. Check the browser microphone indicator turns off on stop/navigation.
- Listen to the preview, upload, reload the library and preview again. Confirm the saved file is mono 8 kHz PCM and selectable in the IVR.
- Select and save the greeting, generate and apply in an idle maintenance window, and verify playback on an actual lab call.
- Attempt removal when referenced by current or prior draft. Confirm it is refused. After both references are cleared, remove and verify it disappears from the library without changing existing generated snapshots.


An uploaded WAV may also serve as the [internal recording notice](recordings.md). A notice referenced by the current or previous draft cannot be removed. The engine checks the content hash and copies the required notice into private spool storage at startup.

## Isolated IVR playback acceptance

A dedicated native SIP/RTP CI scenario now checks the uploaded synthetic greeting audio and DTMF digit 1 routing to an approved phone plus digit 2 fallback to another phone, with two-way RTP and clean teardown. The [first native run](https://github.com/WSIQ838/PBX/actions/runs/50437876636) passed digit 1 and 99 matching greeting packets; digit 2 initially failed after the idle fixture endpoint became unavailable, and the corrected endpoint-registration fixture is pending. Browser microphone compatibility and physical handset playback remain separate acceptance steps.
