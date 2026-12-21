# Conference moderation (development lab)

Under **Conferences**, enable administrator moderation for an individual room. It defaults to off and is independent of participant keypad controls. Save, generate and apply the snapshot in a maintenance window, then open **Conference moderation**. Administrators and operations monitors can view only enabled rooms, aggregate participant counts and whether an active room is locked. Assigned extension users cannot access this page or API.

A configured room is inactive until the first participant joins. A lock affects admission into an existing room, not the participants already joined. The lock is in Asterisk runtime state and expires when the room ends; it is not a durable pre-lock for a future meeting. Current PBX user profiles grant no participant conference-administrator privileges. The page does not reveal caller ID, raw channel identifiers, recordings, PINs or media. The separately opted-in participant removal is described below. Only administrators can submit the two fixed room-level actions, each confirmed in the UI, with fresh status, a matching generated revision and exact startup snapshot, current room count/lock state and independently verified private startup policy. Requests are random-ID local files, limited to eight pending globally and one per room, expire in 15 seconds, and cannot execute against a new engine boot. The engine reads only its private staged policy and validates again immediately before each native CLI command, then re-reads room state to verify the result. Audit records include actor, room, revision and requested action, not a caller's identity. A submitted or unverified receipt is not evidence of success.

Refresh before retrying if the room state changed, the room ended, or a receipt could not be verified. CLI list and lock are separate native operations; these controls are scoped to a **room number**, not a unique conference session. A room that disappears and is recreated with identical count/state in the narrow interval may still be targeted. This is not a host/participant-level authorization or session-specific moderation system and must not be used when such guarantees are needed. There is no automatic kick, mute-all, spying, recording, arbitrary CLI or network management listener. Individual non-host removal is a separate explicit opt-in.

The native conference moderation step [passed in run 50196375214](https://github.com/WSIQ838/PBX/actions/runs/50196375214), verifying both lock and unlock with one synthetic participant remaining connected. The isolated CI fixture starts a Local channel connected to the internal echo application and joins a configured conference profile directly, confirms lock and unlock while the participant remains present, then removes the synthetic channel. It does not validate phone PIN entry or actual conferencing audio. Physical client behavior, host permissions, scheduling and participant-specific moderation remain open.

References: [Asterisk ConfBridge CLI commands](https://docs.asterisk.org/Configuration/Applications/Conferencing-Applications/ConfBridge/ConfBridge-CLI-Commands/).


## Individual participant removal

In a members-only room with **administrator moderation** enabled, optionally
enable **Allow administrator removal of individual non-host members**. This
is off by default; allow at most 100 configured participant positions and
500 member assignments across these rooms. Save, generate and apply normally.
Administrators then see the internal extension number of each eligible active
non-host caller and can explicitly confirm removal of that specific call.
Operations monitors still see aggregate room counts only; neither assigned
extension users nor hosts receive this privilege. Marked hosts are excluded.
The call can rejoin unless admission is locked or the normal PIN and member
rules deny it.

The engine maps an opaque per-boot action identity to an exact PJSIP channel,
unique ID and bridge, and requires the approved phone context, current
ConfBridge application/profile and applied startup policy. It rechecks the
room and identity before the fixed local native action and verifies the
channel's disappearance afterward. A changed channel, stale snapshot or
different boot cannot target a replacement call. Native list and kick are
separate operations, so verification establishes the observed end state,
not atomic causality. No arbitrary channel input, mute-all, participant media or host expulsion is provided. The separate individual audio moderation option follows below. Audit records identify actor, room,
revision and requested operation, not the removed caller. Participant
extension numbers are transient and administrator-only in the portal.

Source/API tests cover role boundaries, host/outsider exclusion, stale
identity and exact command verification. A dedicated native three-member
SIP/RTP scenario [passed](https://github.com/WSIQ838/PBX/actions/runs/50438281109), confirming removal of one attendee while the other attendee and host retain two-way audio. Physical device, consent and
policy acceptance remain separate gates. See the [native CLI reference](https://docs.asterisk.org/Configuration/Applications/Conferencing-Applications/ConfBridge/ConfBridge-CLI-Commands/).


## Individual audio moderation

Enable **Allow administrator server-side mute/unmute of non-host members**
separately from removal, only in approved private moderated rooms with
participant keypad controls enabled. Default off; at most ten rooms may
enable this option. Before enabling, disclose the moderation behavior and
obtain the applicable participant permission. In particular, server-side
unmute can make an attendee's active microphone audible to others; the UI
requires explicit confirmation and permission before unmuting. It does
not control a hardware/device microphone mute or disable self-mute.

The worker cross-checks the exact current opaque identity against the
native ConfBridge participant detail flags, refusing marked, waiting,
unrecognized or ambiguous channels. Only administrators can request the
fixed mute/unmute action for a non-host member; they cannot mute all,
control hosts, or read audio. Mute state is verified from the engine after
the action; if the attendee changes their self-mute state before the
request runs, it is rejected. Native operations and participant keypad
actions are not atomic, and participants may change their state afterward.
The page displays only approved active extension numbers and mute state
to administrators. Operators still see aggregate room counts.

Source tests cover native flag parsing, exact target, role boundaries,
stale state and verified post-action status. The isolated synthetic
SIP/RTP scenario [passed](https://github.com/WSIQ838/PBX/actions/runs/50438795147): the muted attendee received 100 host frames without injecting matching audio; verified unmute restored 100 frames each way; 
physical handset and organizational policy acceptance remain separate.


## Members-only admission

The default PIN-only mode preserves prior routing. In **Conferences**, select **members-only** and explicitly select one or more existing internal extensions. Both authorized extension and current conference PIN are required. Only direct dialing from an approved PJSIP endpoint's generated context can join; the ordinary shared destination and internal transfer context explicitly terminate the call. Caller ID is not used for authorization. The configuration rejects a private room selected as a carrier DID, IVR choice/fallback, or business-hours route. Do not use this mode for invited external callers, conference access through a menu, or call transfer. Existing members cannot be removed while referenced by a room; update the room first. Setting PIN-only requires clearing the member list. Changing the ACL requires generation and maintenance-window application, and does not expel an existing call in the old running configuration. Hosted admission and weekly or one-off booking rules are described below. The [native loaded allow/deny dialplan regression passed](https://github.com/WSIQ838/PBX/actions/runs/50197272922); physical device PIN authentication remains untested.

## Hosted private meetings and weekly admission

Only members-only rooms support these options. Assign host extensions from the existing room member list. Enter a separate 6–12 digit host PIN, distinct from the participant PIN. Both PINs remain redacted after save; leave a PIN blank when editing to retain it. Removing all hosts removes the saved host PIN and restores ordinary members-only admission. New host assignments from an unhosted room require a new host PIN.

After save, generate and controlled restart, a direct call from an authenticated assigned host enters a dedicated marked-user profile with the host PIN; an authenticated non-host member uses the participant PIN. Nonmembers and any shared/transfer/carrier/IVR routing contexts are denied. Attendees wait for a marked host, and the native bridge ejects attendees when the last host leaves. Hosts have no admin bypass, arbitrary channel control, other-participant mute or kick privileges. They are still subject to the room limit and administrator locks, so have a host join before the room fills. Host microphone starts unmuted; attendees retain the configured participant join-muted and self-control behavior. The timeout applies to both roles.

Enable **Limit new joins to a weekly time window** and select an IANA time zone, weekday range and opening/closing minute. Overnight windows belong to their starting day, with both boundary minutes included. The check occurs before answering or prompting for the PIN and blocks outside-window host and attendee calls. Current meetings are not cut off at closing; calls entering the PIN flow before closing can finish admission afterward. Weekly windows do not support holiday exceptions. One-off bookings are a separate admission mode described below.

The native profile checks use documented ConfBridge marked/wait/end-marked options. [Asterisk configuration reference](https://docs.asterisk.org/Latest_API/API_Documentation/Module_Configuration/app_confbridge/). Source tests and the [corrected native loaded-profile/dialplan lab](https://github.com/WSIQ838/PBX/actions/runs/50201090044) passed; the initial check used an older CLI label for END Marked, so it was corrected to check distinct All and Any flags. Real PIN, waiting audio, multi-host lifecycle and time-boundary acceptance are required before deployment.


## One-off conference bookings

For a members-only room, disable weekly admission and enable booking-only
admission. Enter one or more date/time pairs, for example
`2027-02-15T09:00,2027-02-15T11:00`, in the room's selected IANA zone.
The limit is 24 non-overlapping windows per room, each between one minute and
seven days. Adjacent windows may touch. Past windows stay closed; they never
repeat annually. Ambiguous or nonexistent local endpoints during a daylight
saving transition are rejected rather than silently choosing an offset.

The validated windows are compiled into exact UTC epoch boundaries at snapshot
generation. The engine reads the current epoch once before the PIN/answer step:
start inclusive, end exclusive. Both assigned hosts and attendees must satisfy
the admission window as well as the existing member ACL and PIN. Existing
meetings are not ended at the boundary, and someone already entering their PIN
can finish admission afterward. Keep the system clock and timezone data
accurate and generate/apply after updating bookings or timezone rules. Removing
all bookings requires explicitly disabling booking-only mode.

The rule is room admission, not a calendaring service: no external invites,
automatic calendar synchronization, automatically generated PINs, or
automatic external-calendar or weekly-window collision checks. Assigned members can list upcoming saved bookings in their personal extension portal and download a private, tentative iCalendar file. Calendar events use UTC, stable per-installation room/window identities, and contain no PIN or other member identities. They are not proof that the engine has applied the draft. Downloaded files remain sensitive and imports are not automatically updated or cancelled. Source tests cover timezone offsets,
DST refusal, overlaps, limits, host/attendee gates and common-context denial;
the [isolated Docker regression](https://github.com/WSIQ838/PBX/actions/runs/50220773561) passed native loaded booking-dialplan checks.
Live device time-boundary and PIN acceptance remain pending.

### Cross-room booking conflicts

Select **Reject overlap with other one-off rooms sharing a member** on any
booking-only room to prevent an overlapping one-off booking in another room
where at least one phone member belongs to both. Either room selecting this
policy is enough. Comparisons use the validated UTC intervals; one booking
ending at exactly the next booking's start is allowed. This policy is off
by default to preserve existing draft compatibility. Resolve any conflicts
before enabling it. The personal portal and private iCalendar export flag
overlaps among that user's own upcoming one-off windows, even when neither
room opted into exclusive booking. No other room members or PINs are exposed.
Weekly admission, events in third-party calendars, actual room occupancy,
and meetings running beyond a booked window are not conflict-checked.

### Import a static calendar into a room

In the administrator's **Conferences** editor, select the room timezone and
choose **Import calendar booking windows**. Select a UTF-8 `.ics` file (up to
64 KiB) containing up to 24 materialized windows from `VEVENT` entries with explicit UTC
`DTSTART` and `DTEND` ending in `Z`, at whole-minute boundaries. Each
window must last between one minute and seven days. Confirmed or unspecified
event status and opaque or unspecified transparency are supported. A limited
`RRULE:FREQ=WEEKLY;COUNT=3;INTERVAL=2` expands to three occurrences every two
weeks, with COUNT 2–24 and optional INTERVAL 1–4 (default 1). The file must
use UTC, so local wall-clock times may change across DST. The preview lists
every materialized date. Indefinite recurrence, other rule properties,
exceptions, nested alarms/components, floating/local/all-day times, duration-only
events, cancelled/tentative/free events and scheduling requests are rejected.
Export individual UTC events instead for other recurrence patterns.

Use **Preview local calendar**. Only start/end epoch seconds, the selected room
timezone and existing room booking rows are transmitted. Event titles,
descriptions, invitees, locations, IDs and other metadata stay in the local
browser parser, are not included in the request and are not stored. The server
validates exact timezone round trips (including DST ambiguity), merges exact
duplicates, and refuses overlap or more than 24 total windows. Inspect the
local dates and corresponding UTC starts, then choose **Merge reviewed windows**.
This changes the unsaved room form only. Review membership/PIN and admission
policy, save the room (normal cross-room exclusive checks still apply), then
generate and apply the engine snapshot separately. This is not an invitation
system, live calendar connection, indefinite recurrence engine or automatic admission.
