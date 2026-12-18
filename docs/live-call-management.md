# Live internal calls

Disabled by default. In the administrator console, select at least two approved
extensions under **Live internal calls**, save, generate and apply the new
snapshot. Select none to disable. Enrollment is not permission to intercept audio.

* Only a connected two-party direct internal call between approved extensions
  is eligible. The native worker checks the originating endpoint context,
  destination, exact unflagged Dial application, two PJSIP legs and their
  bridge/unique identities. Transfers, parking, recording, carrier, conference,
  queue, ringing and additional-leg calls are outside this feature.
* Administrators may disconnect a displayed call after confirmation.
  Operations monitors have read-only access; users have neither permission.
  Only two extension numbers and an opaque, per-worker call ID are exposed.
* Refresh before submitting. The API checks the current revision, applied
  snapshot, worker boot, report freshness and request limits. The engine
  independently rechecks the same call before invoking its private local
  Asterisk hangup command. A receipt is verified only after both original
  channel identities disappear. Submission is audited, not proof of completion.
* A missing, malformed, oversized or stale native observation fails closed.
  Requests expire after 15 seconds and are not replayed across worker restarts.
  Native observation and hangup are separate CLI operations, not an atomic
  Asterisk transaction; a concurrent call or topology change may cause an
  unverified result. Refresh rather than repeatedly issuing controls.
* No audio monitoring, whisper, barge, arbitrary command, remote AMI/ARI,
  transfer, external-call disconnect, or other call manipulation is exposed.

Unit/API tests simulate eligible and ineligible calls, permissions, scope
changes, stale snapshots and verified receipts. The disposable SIP lab adds
two synthetic digest-authenticated endpoints and asserts native disconnect
and BYE on both legs, without a carrier. The [corrected isolated native lab](https://github.com/WSIQ838/PBX/actions/runs/50220479685) passed: both endpoints received BYE and the engine returned a verified receipt. The initial lab could select the preceding bridge's still-fresh status; the corrected test waits for it to clear before establishing the new dialog. Physical-phone acceptance remains
a separate release gate.
