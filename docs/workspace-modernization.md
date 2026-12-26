# PBX workspace modernization

## Verified source baseline (2026-12-25)

The full tracked tree of main at `166f21ce1b3f59dd1b6ebffe1d5078ef4643a6de` was recovered and all 404 file blobs were checked against their Git SHA-1 identities. The inventory contains 79 backend files, 33 Asterisk files, 13 desktop files, 113 test files, 22 workflows, 54 documentation files, 12 branch gateway files and the Compose/PowerShell/PostgreSQL/tooling files. This is a repository-wide inventory and syntax review, not a completed line-by-line security audit or production acceptance.

The existing shell contains 33 page sections. Its dependency-free static HTML, CSS and JavaScript are served by the FastAPI admin process. Asterisk and PJSIP configuration comes from validated Python models, a revisioned Store, and reviewed explicit generated snapshots. The browser phone is bundled from SIP.js using esbuild in the admin Docker image. The desktop app is an Electron HTTPS portal shell. The user workspace must retain server-side account/extension scoping and all existing opt-in media and messaging policies.

## Preserve and extend

| Area | Existing implementation | Remaining work |
| --- | --- | --- |
| Admin console | Configuration, routing, trunk/extension management, provisioning, reports, queue supervision, engine/fleet and deployment | Grouped navigation, better dashboard and editable tables/forms, accessibility and responsive checks |
| Employee client | Assigned-extension settings, directory, favorites, scoped presence, contacts, SMS/MMS, chat, voicemail, meeting bookings and queue feature codes | Task-focused views, shared communication workspace, notification model and accessibility |
| Web phone | Scoped HTTPS profile, SIP.js, internal call, incoming answer/decline, hold, mute, in-call DTMF, media diagnostics and session call history | Persistent foreground phone across navigation with reliable cleanup and permission checks, native transfer and multiple-call design, durable personal call history |
| Desktop/mobile | Foreground browser/PWA and Windows Electron shell with signed-artifact preparation | Tested distribution and independent native/mobile background ringing and push |
| Conferences | Native audio ConfBridge and membership/PIN/booking controls | Video and screen sharing are not current capabilities; require a separate reviewed media architecture |
| Messaging and integrations | Scoped internal conversations, restricted carrier messaging, final-receipt handling, CRM/calendar connectors and explicit directory review | Live provider acceptance, delivery/retry policy, shared/team messaging and unattended synchronization |
| Production platform | SQLite control plane, isolated PostgreSQL core and CDR labs, recovery/provisioning/branch/fleet/security controls | Real Windows and device acceptance, production migration/HA/DR, E911, live carrier, licensing and signing |

Existing source and security boundaries are authoritative. This work is an original PBX design based on familiar business-communications workflows; it does not incorporate third-party interface artwork or source. See the [development roadmap](roadmap.md), [acceptance checklist](acceptance-checklist.md), and [release-security guide](security-release.md) for detailed implementation and release status.

## First UI increment

- Preserve all existing page identifiers, API endpoints, permission checks, control and form identifiers.
- Distinguish administrator, operator and assigned-employee workspaces; place company contacts with communications and set the current navigation item's accessibility state.
- Correct the missing personal SMS/MMS page title.
- Use a compact, independently styled dark navigation shell, with a separately scrollable desktop navigation and a responsive mobile layout.
- Separate phone connection/audio setup, dialer, call controls and session history. Provide bounded, prepare-only dial digits, backspace and clearing. The explicit Call action continues to use the existing internal dial validator; the in-call DTMF keypad is distinct and displayed only during an active call.
- Maintain existing close-on-navigation, foreground-only behavior, no emergency or external calls, and all current backend authorization. A persistent phone is a later increment; it needs lifecycle and media tests before changing disconnect behavior.
- No carrier calls, production deployments, migration, or release are authorized by this UI increment.

## Validation status

The baseline was inspected for Python/JavaScript/YAML syntax, frontend page/element consistency, build/test structure and existing role and media boundaries. Focused source tests, a build of the browser bundle and static workspace contract tests are part of the first increment. The native browser echo fixture now additionally checks pre-call dial preparation and in-call keypad isolation. It must pass in native CI before a merge. A live Chromium visual smoke test could not be performed in this executor because the Chromium executable is absent; Docker and real SIP/RTP acceptance remain outstanding.

## Follow-up increments

1. Verify first UI PR and merge only after exact-head CI and visual browser review.
2. Employee task views, persistent phone lifecycle, and fresh dashboard counters: implemented in the second increment; native CI and visual verification remain required.
3. Improve remaining administrator configuration forms and tables while preserving draft/generate/apply safety.
4. Design receptionist and supervisor workflows, transfer/parking affordances, durable personal history, and permissioned notifications.
5. Develop native desktop/mobile and video capabilities as separate reviewed increments with isolated integration tests.
6. Complete production readiness gates from the existing roadmap; do not equate a new UI with release acceptance.

## Second UI increment

- The employee workspace exposes People, My contacts, Voicemail, Meetings, Queue tools, and Phone settings as coherent task views, using existing scoped APIs. Calendar connector secrets, private-import previews, voicemail audio previews and calendar file previews are cleared when leaving their corresponding views. No new carrier permission or automatic dialing is enabled.
- A single existing foreground WSS/DTLS-SRTP phone stays registered across in-app navigation. The compact call dock exposes the current observed state and applicable answer, decline, hang up, hold and mute actions. Opening the phone again reuses the existing controller and does not register a second endpoint. Browser exit, logout, session loss and explicit disconnect retain their cleanup behavior; no SIP password is retained in the hidden form.
- A no-credential, no-idle-renewal HTTPS permission endpoint checks the assigned extension, current generated revision and network binding. While registered, the foreground client checks it every 15 seconds, on in-app navigation and on foreground return, and before placing/answering a call. An error, changed binding or eight-second timeout closes the local phone. Browser throttling can delay timers; this is a UI safeguard, not immediate Asterisk SIP credential revocation. Rotate SIP credentials and apply configuration to revoke independent phones. Unrelated draft changes can also require reconnection because the generated revision must be current.
- The operations dashboard uses recent engine telemetry only, with independently parsed channel/call/processed counters, plus existing deployment identity checks. Missing, duplicate, stale or unavailable counters display as unknown, not zero. Polling does not extend account idle expiry; it stops when leaving the overview. No new engine commands or automatic deployment are introduced.
- Added lease lifecycle and binding tests, account/expiry/role coverage, telemetry parsing and dashboard authorization tests, portal/dock markup contracts, and native CI assertions for a connected call across workspace navigation. Actual native CI results must be checked against the new commit before merging.

This increment does not add multiple SIP calls, native REFER/parking controls in the web client, durable per-user CDR, mobile background ringing, video or a production HA architecture. Those are separate capabilities with distinct acceptance gates.

## Third UI increment — scoped browser phone call features

The browser phone now consumes a saved, assigned-extension call-feature policy
on its HTTPS profile and the non-renewing lease. It provides explicit native
blind REFER only within the existing isolated direct-call-only configuration,
conservative direct-call DTMF transfer/park shortcuts, and prepare-only lot
retrieval and group pickup. No new engine routing, carrier capability or mixed
native REFER policy is introduced. Transfer responses are displayed only as
reported signaling, with bounded timeout and one attempt per dialog; fixed
feature tones are queued without claiming an engine result. See
[Browser phone](webphone.md#transfer-parking-and-group-pickup-controls).

The second increment's 14 exact-head GitHub pull-request workflows completed
successfully at `24e98b8bfad2064e3aebea447ebfed2f41fe3803`. The third increment
adds focused source and browser-fixture assertions and requires new exact-head
CI plus positive native browser feature/media acceptance. Live production
and visual acceptance remain outstanding.

## Fourth UI increment — opt-in saved browser call history

A scoped HTTPS account journal, separate from CDR and the volatile session
history, adds explicit enable, refresh, clear, disable and internal-number
preparation actions. Only bounded browser-observed metadata is saved, up to
100 entries for 30 days. Consent epochs, generated-revision and live-session
checks prevent delayed writes after clear or account changes. SQLite supports
existing installs additively; newly provisioned PostgreSQL lab schemas support
the optional field. Recovery sanitizes consent and metadata rather than
restoring private history. See [the history privacy and retention contract](webphone.md#optional-saved-browser-call-history).

Source tests cover consent, isolation, stale sessions, account reassignment,
credential resets, retention, bounded fields and stale browser callbacks.
Native CI fixture additionally exercises the opt-in toggle, feature-code
redaction, saved history after disconnect, refresh, clear and disable. New
exact-head CI, visual review and production acceptance remain gates.

## Fifth UI increment — receptionist and queue operations workspaces

The assigned employee's **Switchboard** is an independent, responsive view of
the existing internal directory. It filters by name/extension, favorites and
coarse opt-in phone status. Declared and calendar availability are separate
signals, not proof of reachability. The narrow HTTPS read model returns the
directory and the assigned phone's current generated feature policy, without
SIP passwords, TURN credentials, recordings, live call parties, raw engine
reports or any new visibility into other extensions. It does not extend idle
session expiry.

With the single foreground phone, an employee can prepare another internal
extension, select an assigned parking retrieval slot or group pickup, and
review eligible native transfer/park/DTMF transfer controls. Shortcuts only
prepare existing inputs or focus review controls: no INVITE, REFER, DTMF tone
or queue command is sent by navigation. They are checked against the current
generated revision, phone call state, permitted targets and dialog epoch;
the existing phone confirmation, permission lease and native engine are
still authoritative. Parking occupancy is deliberately unknown. There is no
new independent SIP client, multi-line receptionist, or dedicated privilege.

**Queue operations** separates the live wallboard and supervisor membership
from the historical Queue analytics page. It displays independent observation
timestamps, queue-specific filters, aggregate waiting/longest-wait counts,
idle device and paused membership counts (not unique people), and explicitly
enabled agent membership. Operators remain read-only; administrators can
request existing pause/resume/log-in/log-out actions after a confirmation.
Only a verified engine receipt is success. An interrupted or stale receipt
is uncertain, not retried, and must be checked before another action.
Incomplete or mismatched supervisor reports now yield unknown membership,
not falsely logged-out agents. Existing supervisor endpoint clients keep
their original response contract.

Both workspaces use bounded, foreground-only, non-renewing poll requests;
leaving the view, hiding the browser tab, logout, or session changes clears
live data and aborts pending reads. A submitted operation can still execute
at the engine after the browser leaves, so returning shows an uncertainty
notice where applicable. The lab fixtures exercise role denial, session
expiry, opt-in disclosure, selection restrictions, stale responses, native
SIP preparation without INVITE, native operator view-only filtering and
administrator-confirmed queue pause/resume in the disposable engine. Exact
head CI and a visual review remain required; production/Voxtelesys and
physical phone operation are not validated by this increment.

## Sixth UI increment — assigned parking occupancy

A dedicated read-only engine monitor uses only fixed configured lot commands and strictly validates native lot identity, range, enabled/static state, complete parked call rows and exact runtime snapshot. It publishes only occupied numeric spaces and observation timestamps; the assigned HTTPS employee receives only their own lot. Unavailable, stale, mismatched and malformed data are unknown, not empty. Browser expiry clears the displayed observation, and offline recovery removes it. Occupancy is not a reservation and prepares no call automatically. Source tests and disposable native occupancy/retrieval and browser assertions are included; regenerate and restart during a reviewed maintenance window to enable the new staged policy.

The previous fifth increment passed all 18 exact-head GitHub workflows at `ed777786e64fb70c51f694e8b1f483e298a338c7`. This increment requires its own workflow results. The browser remains a single-dialog client; multiple call lines, broader native clients/video and production acceptance gates are still open. No live environment, carrier or emergency testing was performed.

The native parking and second-lot cases passed on the first sixth-increment head; browser direct WSS media and controls also passed. The relay phase regenerated the snapshot without restarting the engine, correctly causing occupancy to become unknown. Its fixture now asserts that exact-snapshot safety boundary instead of expecting empty. The corrected head needs a complete CI run.

### Optional two-line employee phone

The phone connection panel now offers an opt-in two-line mode with a single
SIP registration and two isolated call slots. Explicit hold confirmation,
line selection, answer/dial, and resume are required; the UI does not
automatically switch or mix calls. The native single-line workflow remains
the default, including its guided transfer and park/pickup controls. See
[the phone guide](webphone.md#optional-two-line-calling) for scope and
acceptance limitations.
