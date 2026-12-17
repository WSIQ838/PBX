# Queue administration

A queue still uses a validated static list of existing internal phone extensions. Do-not-disturb members are excluded when generating the snapshot. Per-queue options now include maximum waiting callers (1–100), wrap-up time (0–120 seconds), member penalty (0–20, default 0; higher penalty generally tried later), and explicit agent pause/resume permission. If every member is paused, invalid or unavailable, or a queue is full or its wait limit expires, the caller follows the configured fallback (or disconnects). Busy and wrap-up agents are not treated as absent merely for being occupied.

## Agent feature codes
Enable **Allow agents to pause/resume their own queue** in the queue editor. For queue 201, the assigned SIP phone may dial *45201 to pause, or *46201 to resume receiving new queue calls. A successful command plays a beep; failure uses the error tone. No wildcard or caller-ID-based authorization is used: codes are generated only in each assigned non-DND phone's own context, with its interface fixed by the renderer. These actions affect only the selected queue and do not hang up an active call. The extension portal lists the saved feature codes for the user's assigned phone, not live state. Administrators and operators can view a bounded queue report in Engine status; no remote command interface is exposed.

Pausing is operational state, not a saved draft edit. Do not assume pause state survives restart or recovery; inspect the runtime report and reapply when necessary. Static member removal/addition still requires a draft generation and restart. Dynamic login/logout, supervisor control, queue analytics, callbacks and an agent desktop remain open.

## Deferred call tests
- Set two agents with different penalties, place concurrent lab calls and verify the selected strategy, capacity and wrap-up behavior.
- Pause one agent, verify queue status and that calls still reach the other; resume and verify delivery.
- Pause all active agents and confirm fallback. Repeat with unavailable agents, capacity and timeout.
- Dial both feature codes from a nonmember phone; confirm no authorized control route. Verify codes do not exist in carrier/shared transfer contexts. Confirm a named user cannot change queue membership or obtain another user's control list.
- Check behavior after an idle restart. Only use a disposable lab.

References: [PauseQueueMember](https://docs.asterisk.org/Latest_API/API_Documentation/Dialplan_Applications/PauseQueueMember/), [UnpauseQueueMember](https://docs.asterisk.org/Asterisk_24_Documentation/API_Documentation/Dialplan_Applications/UnpauseQueueMember/), [Asterisk queue sample configuration](https://github.com/asterisk/asterisk/blob/master/configs/samples/queues.conf.sample).
