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
2. Split employee tasks into coherent views without weakening backend scoping or dropping portal controls, then add persistent phone lifecycle tests.
3. Improve administrator dashboard and configuration management while preserving draft/generate/apply safety.
4. Design receptionist and supervisor workflows, transfer/parking affordances, durable personal history, and permissioned notifications.
5. Develop native desktop/mobile and video capabilities as separate reviewed increments with isolated integration tests.
6. Complete production readiness gates from the existing roadmap; do not equate a new UI with release acceptance.
