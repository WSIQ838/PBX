# Queue administration

A queue uses a validated list of existing internal phone extensions, either statically logged in or eligible for dynamic login. Do-not-disturb members are excluded when generating the snapshot. Per-queue options now include maximum waiting callers (1–100), wrap-up time (0–120 seconds), member penalty (0–20, default 0; higher penalty generally tried later), and explicit agent pause/resume permission. If every member is paused, invalid or unavailable, or a queue is full or its wait limit expires, the caller follows the configured fallback (or disconnects). Busy and wrap-up agents are not treated as absent merely for being occupied.

## Custom waiting audio

In the admin greeting library, upload or select an audio track you have
permission to play (mono 8 kHz, 16-bit PCM WAV; maximum 60 seconds).
In the queue editor, choose it under **Waiting audio**. Save the draft,
generate the configuration, then apply it with the normal controlled
engine restart. An empty selection retains the original ringback tone.
Each selected track loops while callers wait for that queue, including
after a recorded queue's consent or decline path. Recording notices
and consent requirements are not replaced by waiting audio.

The active engine builds one private music class for each selected
queue containing only its approved digest-verified WAV. The packaged
default parking/conference music class is unchanged. Removing a track
requires clearing references in both the current draft and recovery
point; the usual encrypted backup includes referenced WAV assets.
The source tests verify these protections. The [disposable native SIP fixture](https://github.com/WSIQ838/PBX/actions/runs/50437677193) passed with 150 matching synthetic waiting-audio RTP frames; test listening volume, actual
phone playback and disclosure requirements before production use.


## Agent feature codes
Enable **Allow agents to pause/resume their own queue** in the queue editor. For queue 201, the assigned SIP phone may dial *45201 to pause, or *46201 to resume receiving new queue calls. A successful command plays a beep; failure uses the error tone. No wildcard or caller-ID-based authorization is used: codes are generated only in each assigned non-DND phone's own context, with its interface fixed by the renderer. These actions affect only the selected queue and do not hang up an active call. The extension portal lists the saved feature codes for the user's assigned phone, not live state. Administrators and operators can view a bounded queue report in Engine status; no remote command interface is exposed.

Enable **Require agents to log in after engine restart** to use dynamic membership instead of preloaded members. For queue 201, assigned non-DND phones dial *47201 to join and *48201 to leave. These exact routes cannot enroll another phone, inherit its caller ID, or add unassigned agents. Login uses the configured member penalty. A repeated login/logout is treated as already satisfied; active-call interruption is not intended. Dynamic queues start without members and route to fallback when nobody is available. Dynamic membership does not persist across a full engine restart. Pause/resume remains independently opt-in; only logged-in members can pause/resume.

Pausing and joining/leaving are operational state, not saved draft edits. Do not assume pause state survives restart or recovery; inspect the runtime report and reapply when necessary. Changing the configured list of eligible agents or enabling dynamic membership requires a generated draft and engine restart. Supervisor control, queue analytics, callbacks and an agent desktop remain open.

## Deferred call tests
- Set two agents with different penalties, place concurrent lab calls and verify the selected strategy, capacity and wrap-up behavior.
- Pause one agent, verify queue status and that calls still reach the other; resume and verify delivery.
- Pause all active agents and confirm fallback. Repeat with unavailable agents, capacity and timeout.
- Dial both feature codes from a nonmember phone; confirm no authorized control route. Verify codes do not exist in carrier/shared transfer contexts. Confirm a named user cannot change queue membership or obtain another user's control list.
- For a dynamic queue, verify the empty starting state, own-agent login/logout, repeated attempts, penalty, fallback, unauthorized and DND denial, and pause/resume only while logged in. Check behavior after an idle restart. Only use a disposable lab.

References: [AddQueueMember](https://docs.asterisk.org/Certified-Asterisk_20.7_Documentation/API_Documentation/Dialplan_Applications/AddQueueMember/), [RemoveQueueMember](https://docs.asterisk.org/Asterisk_20_Documentation/API_Documentation/Dialplan_Applications/RemoveQueueMember/), [PauseQueueMember](https://docs.asterisk.org/Latest_API/API_Documentation/Dialplan_Applications/PauseQueueMember/), [UnpauseQueueMember](https://docs.asterisk.org/Asterisk_24_Documentation/API_Documentation/Dialplan_Applications/UnpauseQueueMember/), [Asterisk queue sample configuration](https://github.com/asterisk/asterisk/blob/master/configs/samples/queues.conf.sample).


## Queue analytics

Administrators and operations monitors can open **Queue analytics**, which displays an aggregate-only report generated from the Asterisk queue log on the engine every approximately 15 seconds. The worker reads at most the last 512 KiB of the current file, counts events within the previous 24 hours and publishes only counts/timing totals, never caller IDs, channel IDs, call-level logs or recording links. A stale, missing or truncated report is labelled. It distinguishes entry, connection, normal completion, abandon, timeout, empty/key exit and unanswered ring attempts. Average waits use valid CONNECT samples; average talk duration uses valid normal completion samples.

These are event counts in a bounded sample, not unique calls, exact abandonment/service-level percentages, a full historical ledger or billing data. Events can cross the start/end of the sample, and a single caller can enter a queue multiple times. The default Asterisk queue log is engine-local and may be lost on recreation; persistent historical storage, log rotation/retention policy, per-agent reporting, SLA targets and call listening/whisper/barge remain open; separately enabled administrator queue membership actions are described below. Current engine member state is available in **Engine status**. No AMI, ARI, Docker control socket or remote call control is exposed. CI seeds synthetic queue events without placing any calls.

## Administrator queue supervision (opt-in)

Enable **Allow administrators to control assigned queue agents** on a queue, save, generate and explicitly restart the engine as usual. In **Queue operations**, an administrator can pause/resume an existing assigned agent or log in/out an assigned dynamic agent. Operations monitors see membership but cannot issue changes. DND agents are excluded; static agents cannot be added/removed. Logging in applies the assigned penalty in the generated policy. Membership means queue presence and pause state, not SIP availability.

The API publishes a bounded, boot- and snapshot-bound request to the existing generated volume. The non-root engine worker reads it and constructs one of four fixed Asterisk CLI operations with validated numeric identifiers, then separately checks queue state. No arbitrary commands, AMI, ARI, Docker socket, network management port, or call listening is enabled. Requests expire after 30 seconds and do not replay across engine restart or snapshot replacement. A fresh engine report and matching saved/generated revision are required. The API audits the actor, action and target. If the result is unverified, do not assume the operation failed or retry until you refresh and check membership. This does not listen to, record, terminate, or transfer active calls.

CI verifies actual membership controls in the disposable Linux container, not live calls. Persistent historical agent analytics and listen/whisper/barge remain separate, unimplemented features. 

## Agent event analytics

Enable **Report aggregate agent activity** for a queue only when appropriate for your organization's policy. Once generated and applied, the engine aggregates only assigned numeric PJSIP agents' connect, completed-call and unanswered-ring events within the existing 24-hour, 512 KiB queue-log sample. It reports count metrics and average sampled connected wait and completed talk, never raw caller names, numbers, call IDs, recordings or conversation content. The administrator and operations-monitor roles can see the results; extension users cannot. Disabling the flag or removing an agent in the saved draft suppresses their rows immediately, even before restart. At most 250 queue/agent pairs are reported and truncation is indicated.

The report is an event sample, not unique-call counts or payroll/billing-grade performance data. It does not preserve a persistent agent history or evaluate service-level targets, and does not itself provide call monitoring. The separate consent-only supervision policy is described below.

## Measured connection thresholds

Queue analytics now reports the percentage and count of valid CONNECT wait
samples that were at most 30 seconds and at most 60 seconds, for queues and
explicitly enabled assigned-agent rows. Each percentage uses the number of
measured threshold samples, not entered calls, not unique callers, and not
abandoned or unanswered calls. Invalid wait values do not enter either
denominator. The current 24-hour sample remains size-bounded; partial
samples are labeled. This is not a reconciled contractual service level.


## Optional consent-only supervisor feature codes

First configure [explicit caller-consented queue recording](recordings.md)
for an approved queue and all its agents. Then edit that queue and choose
the maximum approved supervisor mode (disabled, listen, whisper or
barge), assign specific existing supervisor extensions separate from queue
agents, and upload a separate supervision disclosure. This must clearly
describe the particular approved listening/coaching/joining behavior to
both parties. It plays before the caller consent instructions and again
to the agent before bridging. Review the notice, organizational consent
policy and access requirements before enabling it; no background or
undisclosed monitoring feature is provided.

The engine tags only the agent leg of an affirmative consented queue call.
Ordinary or declined calls have no matching supervision tag, including
other calls involving the same agent. Recorded queues disable transfers,
pickup and SIP forwarding requests. The approved supervisor's own
authenticated SIP context provides the exact following codes:

- `*51<queue>*<agent>`: listen to a matched bridged call.
- `*52<queue>*<agent>`: listen and speak to the agent if whisper (or barge)
  was explicitly approved.
- `*53<queue>*<agent>`: listen and speak to both parties if barge was approved.

The assigned user's portal lists only the codes for their permission. The supervisor's own call skips the built-in channel-name introduction; this does not suppress caller/agent disclosures or the recording beep.
For example `*51201*102` requests listening to approved agent 102's
consented call in queue 201. No caller ID, arbitrary channel name, wildcard
dialing or general Asterisk command is accepted. Hang up or press 0 to
exit; the engine bounds the supervision call to 120 seconds. The generated
dialplan writes a NOTICE for the attempt with fixed supervisor, queue,
agent and mode; it is not proof that the supervisor heard audio.
The supervisor must be approved to access confidential communications;
the ordinary CDR/console log is not an immutable access audit. Do not use
the feature without reviewed organizational authorization and notice
requirements. If disabling recording, remove the supervision assignments
and disclosure first, then remove the queue from recording policy.

[Native synthetic media tests](https://github.com/WSIQ838/PBX/actions/runs/50394304129) passed listening without injection, agent-only whisper, two-party barge and refusal of declined calls. Real-device media, notice playback
and actual operational acceptance remain necessary.
Reference: [Asterisk ChanSpy](https://docs.asterisk.org/Latest_API/API_Documentation/Dialplan_Applications/ChanSpy/).


## Live aggregate contact-center wallboard

Enable **Show live aggregate queue wallboard to administrators and operators**
for each intended queue in Call queues. Save, generate and apply the matching
configuration. The default is off, independent of history, agent reporting
and supervisor-control permissions. The Queue operations page displays the
live wallboard; it requests a fresh snapshot approximately every five seconds
while visible and clears it on navigation, logout, hidden tab or failed
refresh. It shares a queue filter with the separately enabled supervisor membership panel. No new control permissions or arbitrary Asterisk commands are added.

The private engine worker reads the native `queue show` status and produces
only the selected queue number, waiting count, longest measured wait (seconds)
and aggregate membership/device counts: idle, busy/ringing, paused,
unavailable/invalid, unknown and logged out. DND-excluded members do not
count. Paused members take precedence over device state and an in-call member
counts as busy even if the device reports idle. Idle is **not** a guarantee of
eligibility to receive the next call: wrap-up, penalty, queue policy and the
current device state can affect delivery. Dynamic members who are absent from
the current verified queue are counted as logged out; unexpected static or
unapproved member rows invalidate the report. An empty queue has a waiting
count of zero and no active wait.

The worker is read-only, uses the engine's private startup policy, publishes
a bounded sanitized snapshot atomically and stops reporting ready when the
generated snapshot changes. The API verifies the exact active revision and
snapshot, a 15-second freshness window, exact configured queue scope, count
consistency and bounded fields. An incomplete or unrecognized native report
fails closed instead of showing false zeroes. No raw channel names, caller
numbers, individual agent numbers or media are published by this feature.
Existing operator roles can see only the aggregate wallboard; ordinary
extension users cannot access it. No external dashboard or public endpoint
is configured. Synthetic source/API tests exercise parser and scope; the
expanded native queue waiting-audio scenario additionally checks waiting
count, measured wait and teardown in CI.
