# Core services development build 0.2.0

## Upgrade and security

Do not replace an operational phone system or forward public ports. Keep the admin port bound to 127.0.0.1 (plain HTTP and a bearer token). Keep the existing .env and named volumes. Back these up securely before changing a deployed lab. Do not copy secrets to Git.

Before pulling, inspect `git status --short` and `git diff -- compose.yaml`. If the Compose file was locally edited, preserve the local file privately and resolve the merge manually; the new CDR volume and original loopback-only admin binding must remain intact. Use .env for SIP LAN binding and advertised host, not hardcoded port changes. On the intended release branch:

```powershell
docker compose config --quiet
docker compose up -d --build
docker compose ps
```

Sign in locally, save changes, open Deployment, generate, then restart in a maintenance window. A saved/generated revision is not a confirmation of Asterisk application. Verify actual runtime and logs. Old configurations still load, with the new service lists empty.

## Acceptance checklist (manual hardware/carrier testing deferred)

- [ ] Two extensions register and call each other with two-way media. Dial *43 for an echo check.
- [ ] Configure DND, ring duration and internal always/unanswered forwarding. Confirm cycles are rejected, DND members are excluded from group/queue dialing and mailboxes or internal fallback receive direct calls. Group/queue calls do not follow per-member forwarding.
- [ ] Enable internal transfer for test extensions, verify #1 blind and *2 attended transfer on direct calls. Verify paid numbers are not reachable via transfer, carrier cannot initiate transfer, native SIP REFER remains disabled. Do not enable on production until validated.
- [ ] Ring group: simultaneous and sequential calls, answered call does not proceed to fallback; no answer reaches fallback.
- [ ] Queue: available agent rings, full/empty/unavailable queue exits as configured; answered call ends without dialing fallback. Queue timeout is subject to Asterisk's agent ring/retry behavior.
- [ ] Voicemail: caller can leave a message, mailbox owner can retrieve with *97, incorrect PIN fails; verify MWI.
- [ ] IVR: each configured digit reaches the intended destination; invalid and timeout reach fallback. Default lab sound is a beep; upload a valid mono 8 kHz 16-bit PCM WAV greeting (<=60 s), generate and confirm it plays locally. Test invalid files and missing references. Verify saved preview, browser microphone capture, reference-protected removal and playback of the generated WAV. The prior draft also protects its referenced prompt.
- [ ] Business hours: test open/closed time and timezone against a schedule intentionally configured for current local time. Check after midnight on the day following an overnight shift and that exact closure dates override open windows. Opening and closing minutes are included; closure dates follow the selected timezone and include the year. Test custom weekday and split-shift windows; empty custom mode always routes closed. A fixed annual MM-DD closure recurs each year and overrides every shift; the optional US federal observed preset calculates standard weekday and weekend-substitution closures, including the December 31 year boundary. Other one-off/local calendars are not inferred. A shift is assigned to its opening weekday. See [business hours](business-hours.md).
- [ ] Conference: wrong PIN denied, correct PIN joins, participant limit applied, both directions of audio. Enable participant controls and verify *1 toggles only your microphone, *2 plays the count to you, *0 leaves; join muted requires controls. Set a short individual session limit and confirm the timeout removes only that participant.
- [ ] Engine status: wait for recent report, verify endpoints/contacts/registration against CLI; stopping engine must eventually mark report stale. Startup metadata is advisory only.
- [ ] History: verify Asterisk writes CDR CSV and admin reads recent entries. Check privacy, retention and disk growth; automatic rotation/retention policy is not implemented.
- [ ] Recreate/restart services and verify existing setup and voicemail persist.
- [ ] Confirm restoring the previous draft increments revision without applying changes; inspect restored credentials/routes before generating again. Verify audit history displays save/generate/restore, not secrets.
- [ ] With a separate approved Voxtelesys test account/number, route inbound to a service and exercise authorized outbound only; no general dialing or emergency service. If a separate backup trunk is configured, test the explicitly approved same destination with the primary unavailable, confirm no duplicate call or unexpected charges, verify distinct provider source networks and caller ID. Failover is only attempted on CHANUNAVAIL, not busy/no answer or all SIP errors.
- [ ] Ensure local admin only, secure credentials, no unauthenticated or excessive external access.

## Conference participant controls

The administrator can enable a keypad menu for a PIN-protected room. Participants may toggle their own microphone using `*1`, hear a private count using `*2`, and leave using `*0`. These actions apply within the active conference and are distinct from direct-call transfer feature codes. Set **Join muted** only when the keypad menu is enabled. The per-participant session limit is 0 (unlimited) to 240 minutes, measured from entry, not a scheduled meeting end. All participants remain non-admins; the menu cannot lock the room, dismiss other callers or execute other dialplan destinations. DTMF passthrough and conference text messaging are explicitly disabled. PINs remain redacted and existing room settings are preserved on upgrade. Members-only rooms can optionally use a separate approved host role and weekly admission window; see the [conference moderation guide](conference-moderation.md). This is not calendar booking or a general participant control console. Actual PIN and media/keypad behavior needs physical lab acceptance.

## Engine inspection

```powershell
docker compose exec asterisk asterisk -rx "dialplan show pbx-destinations"
docker compose exec asterisk asterisk -rx "queue show"
docker compose exec asterisk asterisk -rx "voicemail show users for pbx"
docker compose exec asterisk asterisk -rx "confbridge list"
docker compose exec asterisk asterisk -rx "cdr show status"
docker compose exec asterisk asterisk -rx "pjsip show contacts"
```

Never share logs containing secrets, caller identifiers or PINs. Source and config-generation checks are not evidence of live calling, billing accuracy, or production readiness.

Asterisk references:
- [Queue application](https://docs.asterisk.org/Latest_API/API_Documentation/Dialplan_Applications/Queue/)
- [ConfBridge configuration](https://docs.asterisk.org/Configuration/Applications/Conferencing-Applications/ConfBridge/ConfBridge-Configuration/)
- [Voicemail application](https://docs.asterisk.org/Configuration/Applications/Voicemail/)
- [Time-based routing](https://docs.asterisk.org/Asterisk_22_Documentation/API_Documentation/Dialplan_Applications/GotoIfTime/)
- [Call detail records](https://docs.asterisk.org/Configuration/Reporting/Call-Detail-Records-CDR/CDR-Specification/)

Schedule rendering uses [GotoIfTime](https://docs.asterisk.org/Asterisk_21_Documentation/API_Documentation/Dialplan_Applications/GotoIfTime/) and [STRFTIME](https://docs.asterisk.org/Asterisk_21_Documentation/API_Documentation/Dialplan_Functions/STRFTIME/).

- [ ] CDR report: after lab calls, verify substring filters, disposition and inclusive UTC date ranges; compare the filtered rows to downloaded CSV. Confirm named operators can export, extension users cannot, and export is recorded in audit history. Reports are limited to the recent 200 CDR rows, not unique calls or billing data.

## Optional ring-group and queue answering-agent transfers

Enable internal transfers on **every** assigned phone extension; each must
have pickup group 0. Then enable **Allow answering members/agents to
transfer internally** on that specific ring group or queue. An answering
agent can use #1 (blind) or *2 (attended) to transfer to an exact existing
phone extension. The caller does not receive the transfer permission.

The agent-transfer dialplan uses a separate phone-only context, honors
validated phone forwarding and DND, ignores SIP call-forward/redirect
requests, and grants no second bridge transfer, parking or recording
permission. The optional service fallback also uses this restricted context.
No carrier destinations, feature codes, groups, queues, conferences or
menus exist in it. Native SIP REFER remains disabled. Static and dynamic
members obey the same explicit permissions. This feature is off by default.

In an isolated lab, verify both transfer types against a consenting phone,
transfer failure, forbidden caller-initiated transfer, nonexistent and
external number refusal, a DND/forwarded target, and an unapproved member.
A loaded dialplan is not evidence of an actual transfer.

The native internal SIP feature CI matrix has separate synthetic ring-group and queue answering-agent transfer scenarios. They verify post-transfer PCMU RTP and disconnect using fixed internal dial targets; both group and queue scenarios [passed](https://github.com/WSIQ838/PBX/actions/runs/50398777257) with 100 matching PCMU payloads in each direction and orderly disconnect. [Native attended transfer](https://github.com/WSIQ838/PBX/actions/runs/50399264826) also passed consultation and post-transfer RTP. External transfer, SIP REFER and live provider operations are not enabled or tested by these scenarios.

### Compare with external calendar availability

In **My extension → Upcoming private meetings**, select a UTF-8 iCalendar
**VFREEBUSY** snapshot from your calendar application. It must contain one
VCALENDAR (version 2.0) with a VFREEBUSY component and at most 500 periods in
64 KiB. UTC timestamps only; an end timestamp or positive RFC 5545 week/day/time
duration of at most 31 days is accepted. BUSY and BUSY-UNAVAILABLE mark busy
periods, BUSY-TENTATIVE is separately counted, FREE is ignored. A booking
ending exactly when a busy period starts (or vice versa) is not a conflict.
The comparison includes all saved upcoming bookings visible to your assigned
extension, not just the first 24 shown. Results are advisory and cleared when
refreshing the portal or leaving the page. It never changes admission or sends
an invitation.

The selected file is read locally in the browser. Neither the contents nor
busy intervals are sent to the PBX or an external service, and metadata such
as attendee addresses, calendar UID and URL is ignored. No calendar file is
stored or cached. Ordinary VEVENT calendars, recurrence rules, calendar
subscriptions and vendor authentication/sync are outside this feature's scope.
Use only the free/busy snapshot you intend to compare; a snapshot may be
outdated or incomplete. Reference: [RFC 5545 VFREEBUSY and FREEBUSY](https://www.rfc-editor.org/rfc/rfc5545.html).

### Finite weekly reservation series

In the conference editor, enter the room timezone and use **Repeat a private
booking**. Choose the first local start/end, 2–24 occurrences and an interval
of one to four weeks. Preview shows the exact local and UTC dates, including
offset changes over daylight saving. Nonexistent or ambiguous local endpoints,
overlaps and more than 24 total merged bookings are rejected. Exact duplicates
merge without adding another booking. The preview does not change the saved
draft, existing room or Asterisk. Merge into the ordinary booking field,
review every date, select members-only booking admission and save the room.
Existing cross-room exclusive-booking checks continue to apply when the draft
is saved. The series is materialized into finite one-off windows; there is no
indefinite weekly reservation, external calendar sync, automatic extension
of dates or live engine change.

The Asterisk image explicitly sets the default music-on-hold class to the bundled Alpine `asterisk-sounds-moh` WAV directory outside the mounted data volume; CI checks the installed assets and loaded class. This does not establish custom hold-music upload or real endpoint/codec acceptance. Package/license review remains a release gate.

A dedicated synthetic hosted conference CI scenario attempts member-only admission, host PIN denial for attendee, waiting-attendee media isolation, host-arrival media and automatic attendee disconnect after the last host leaves. The [native hosted conference test passed](https://github.com/WSIQ838/PBX/actions/runs/50400883084), including 100 matching media payloads in each direction after host join and zero matching waiting-attendee payloads; this is not physical phone or external meeting acceptance.

A separate isolated booking-gate fixture creates finite UTC admission windows relative to its disposable runner clock and attempts approved member calls during the open window and denials during future/expired windows. It also checks outsider rejection and open-room RTP. The [native gate check passed](https://github.com/WSIQ838/PBX/actions/runs/50401129290) with 100 matching PCMU payloads each way and the expected denials. Exact transition/overrun behavior remains a separate live acceptance task.

## Native SIP REFER in the isolated direct-call lab

An administrator can explicitly enable **Allow native SIP REFER** on an
extension. It is off in existing configurations, separately from DTMF
feature-code transfer, and may be saved only in a dedicated direct-call
configuration with three or more phones, no trunks, inbound or outbound
routes, ring groups, queues, IVRs, conferences, schedules, mailboxes,
recording, monitoring, parking, pickup or DTMF feature transfer.
Use a disposable project, not a live deployment.

Only the specifically approved endpoint gets `allow_transfer=yes`.
Both legs receive the explicit `pbx-native-refer` transfer context; it
contains only exact configured phone numbers, no echo/feature codes,
include, dial patterns or `external_replaces` handler. Generated direct
dials decline endpoint redirections. Configurations mixing native REFER
with the previously supported service, recording or external routing
policies are rejected rather than silently applying an unsafe combination.
Internal configured forwarding and DND still apply.

The new disposable SIP fixture exercises blind REFER to an exact internal
phone, refusal of an unknown target and denial of a native REFER from an
unapproved endpoint. It requires native REFER acceptance, independent native engine channel-count evidence of transferor departure, original-callee/target bidirectional synthetic RTP and teardown. The first native attempt accepted and routed the transfer: the engine showed the original callee and target in the same bridge, but the fixture did not observe its expected final NOTIFY/BYE pair. The corrected fixture uses an independently refreshed engine count, observes signaling when available, and verifies zero channels after teardown. Source checks confirm the default and rejection of mixed
configurations. Native CI results are recorded when the job completes.

Physical handset interoperability, local attended REFER and broader
production transfer combinations remain unverified. The existing
feature-code blind/attended transfer implementation remains available in
ordinary configurations. [Asterisk remote attended-transfer behavior and
TRANSFER_CONTEXT](https://docs.asterisk.org/Configuration/Channel-Drivers/SIP/Configuring-res_pjsip/res_pjsip-Remote-Attended-Transfers/)
explains why external replacements are not enabled in this first mode.

The [corrected native blind REFER scenario passed](https://github.com/WSIQ838/PBX/actions/runs/50710924152/job/156481004954): unapproved endpoint and unknown number denied, observed NOTIFY 100/180/200, independently reported only the two surviving engine channels, matching original-callee-to-target PCMU (100 frames per direction), and verified zero native channels after teardown. The fixture did not observe transferor BYE; independent native channel count proved departure.
