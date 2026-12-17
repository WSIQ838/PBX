# Auto-attendant greeting management

Sign in locally as an administrator and open **Auto attendants**. Upload a mono 8 kHz 16-bit PCM WAV (up to 60 seconds, maximum 60 unique library assets), or choose **Record greeting**. A compatible local browser requests microphone access; the microphone stream stays in the browser until you deliberately upload the resulting WAV. Stop manually or wait for the automatic stop (59 seconds); browser audio decoding and offline resampling produce a bounded 8 kHz mono 16-bit WAV. Preview with the audio control, enter a greeting name, then upload. If microphone capture/decoding is unavailable or permission denied, use a compatible WAV. Leaving or rebuilding the page cancels recording and releases microphone access.

The server canonicalizes and content-addresses the uploaded WAV, with duplicate audio stored once. The library offers authenticated previews and audited removal. A greeting cannot be deleted if referenced by the saved draft or previous draft recovery point. Reassign the IVR to a different prompt, save, verify the recovery point and only then remove the unused greeting. Current/previous generated snapshots separately retain copied audio; deleting a library item does not modify those snapshots or change running calls. A rare filesystem cleanup error can leave an unregistered orphan; it is not returned as a playable library entry. Restored encrypted backups may reintroduce old greetings.

No background capture, automatic upload, TTS, call recordings or voicemail recording access are included. Browser microphone support, audible quality and live IVR prompt playback require later interactive validation.

## Deferred tests
- Deny microphone permission, retry and capture a short greeting. Check the browser microphone indicator turns off on stop/navigation.
- Listen to the preview, upload, reload the library and preview again. Confirm the saved file is mono 8 kHz PCM and selectable in the IVR.
- Select and save the greeting, generate and apply in an idle maintenance window, and verify playback on an actual lab call.
- Attempt removal when referenced by current or prior draft. Confirm it is refused. After both references are cleared, remove and verify it disappears from the library without changing existing generated snapshots.


An uploaded WAV may also serve as the [internal recording notice](recordings.md). A notice referenced by the current or previous draft cannot be removed. The engine checks the content hash and copies the required notice into private spool storage at startup.
