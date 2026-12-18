# PBX

An independently developed, self-hosted phone system using Asterisk/PJSIP, with an original administration interface and first-class Docker Desktop for Windows installation instructions. Voxtelesys is the initial provider target; a generic compatible SIP trunk may use the same lab settings.

**Version 0.2.0 — development/lab build (feature branch). Not a production replacement yet.** The 0.1.0 foundation was installed and Asterisk loaded two extensions on the owner's Windows Docker host. The new 0.2.0 branch has not been installed on that host. No live Voxtelesys call, SIP media, emergency calling, TLS/SRTP or public administration access is claimed. Do not migrate operational numbers or routes to this build until validated and approved.

## Latest development update — December 17, 2026

Development is tracked in [PR #1 — Core PBX services](https://github.com/WSIQ838/PBX/pull/1) on `feature/core-pbx-services-v0.2`. See the [versioned changelog](CHANGELOG.md) for all changes and the [roadmap](docs/roadmap.md) for open work. Hardware and live carrier tests are deferred until the system build is ready.

| Component | What was added in 0.2.0 |
| --- | --- |
| Extension management | Ring duration, do-not-disturb, extension-to-extension call forwarding, internal transfer permissions, echo test and validated bulk CSV onboarding |
| SIP trunks | Multiple isolated trunks, individual registrations, exact per-trunk inbound routes, opt-in unavailable-channel failover, exact outbound permission enable/disable, weekly time windows, connected-call limits and mandatory local concurrency/daily admission/attempt-spacing limits |
| Call parking and pickup | Opt-in shared internal parking lot, ten retrieval spaces, timeout to a selected member, scoped *8 pickup groups |
| Ring groups and queues | Parallel/sequential groups, static or opt-in dynamic queue agents, phone login/logout, distribution, priorities, capacity, wrap-up, scoped pause/resume codes and fallback |
| Auto attendant | DTMF key routing, timeout/invalid-key fallback, validated WAV greetings, microphone capture, preview, reference-safe removal |
| Voicemail | PIN-protected mailbox and *97; opt-in assigned-user visual voicemail preview (latest ten supported messages) and separately enabled native read/unread/delete; opt-in TLS SMTP notifications and optional WAV attachment |
| Business hours | Standard weekly or custom daily/split/overnight shifts, exact-date, fixed annual and recurring weekday closures, optional US federal observed calendar, IANA timezone and open/closed destinations |
| Conferences | PIN-protected bridges with participant limits, optional own-mute/count/leave keypad controls, join-muted, per-participant session timeout, members-only host lifecycle and weekly admission windows |
| Live internal calls | Opt-in two-party direct call status, operator read-only access and administrator disconnect with verified receipts |
| Call recordings | Opt-in internal recorded call code, approved extension pairs and spoken notice, administrator-only playback, bounded retention |
| Historical reporting | Optional persistent bounded CDR archive, configurable retention, daily UTC totals, paginated filters and audited 5,000-entry CSV |
| Call history | Authenticated recent CDR records (up to 200 rows), source/destination/date/disposition filters, record summary and audited CSV export |
| Queue supervision | Opt-in administrator pause/resume and dynamic login/logout for assigned agents, current boot/snapshot checks and engine-verified membership; operators view only |
| Queue analytics | Read-only administrator/operator queue event counts, completion/abandon/timeout, unanswered rings and bounded average wait/talk duration; opt-in per-agent totals for assigned agents; separately enabled persistent 30-day UTC queue/agent history with date and queue filters; no caller data in summary |
| Engine monitoring and deployment | Periodic read-only status with stale detection, private startup snapshot isolation, exact running snapshot identity and optional controlled Windows apply helper |
| Recovery and audit | Previous-draft restoration, configuration activity history, credential redaction and revision checks |
| Offline volume recovery | Separate encrypted all-volume archive helper, offline validation, restore only into fresh Compose volumes and revoke restored sessions |
| Scheduled configuration archives | Optional encrypted snapshots inside the administrator, separate passphrase file, interval and retention, recovery-only status; full-volume schedule still open |
| Portable configuration backup | Recovery-token-only, encrypted export/import of saved configuration, named accounts and custom WAVs; explicit apply remains separate |
| Phone setup | Manual SIP connection profile, random credential rotation, opt-in short-lived HTTPS generic/Yealink V73/Grandstream GXP21xx enrollment, matching read-only user profile |
| Identity and portal | Named administrators, operations monitors and extension users; department labels, expiring opaque sessions, scrypt password hashing, optional or policy-required TOTP MFA, personal extension preferences, searchable directory, private per-account favorites and opt-in coarse presence |
| Installable web app | HTTPS manifest, original app icons and network-only standalone shell; foreground WebRTC lab on supported desktop/mobile browsers |
| Messaging | Opt-in administrator Voxtelesys SMS/MMS preview and restricted outbound test adapter, duplicate-attempt guard, provider status lookup; separate optional inbound test receiver with bearer authentication, scoped allowlists and bounded admin inbox; no live verification |
| Windows desktop client | HTTPS-only foreground portal/web phone shell, ephemeral session, exact-origin navigation and audio-only permissions, direct NSIS x64 installer workflow (unsigned lab, explicit owned-file manifest) |
| Browser phone | Opt-in private HTTPS/WSS + DTLS-SRTP browser client, scoped profiles, internal calling, answer/decline, hold, mute, DTMF; no verified media yet |
| Secure internal lab | Optional HTTPS administrator and TLS-only SIP with mandatory SDES-SRTP; separate overlay and certificates; carrier trunks disabled |
| Docker / deployment | Additional persistent CDR/telemetry volumes, generated service and audio files, expanded Docker smoke validation, Windows host listener/reserved-port preflight and conflict reporting |

**Build evidence:** 137 local automated source/API tests passed plus the JavaScript WAV encoder and three browser-phone controller checks; JavaScript and shell syntax and YAML parsing checked. Intermediate 0.2.0 Docker checks passed through internal forwarding and DND ([CI](https://github.com/WSIQ838/PBX/actions/runs/49971996055)). The named-account revision also passed [Docker CI](https://github.com/WSIQ838/PBX/actions/runs/49972942634). The encrypted-backup Docker validation also passed ([CI](https://github.com/WSIQ838/PBX/actions/runs/49973707775)). The [schedule](https://github.com/WSIQ838/PBX/actions/runs/49973892185) and [reporting](https://github.com/WSIQ838/PBX/actions/runs/49974124115) Docker checks also passed. The [parking/pickup Docker check](https://github.com/WSIQ838/PBX/actions/runs/49974867511) passed. The [queue administration Docker check](https://github.com/WSIQ838/PBX/actions/runs/49975195343) passed. The [phone setup Docker check](https://github.com/WSIQ838/PBX/actions/runs/49975566883) passed. The [greeting Docker check](https://github.com/WSIQ838/PBX/actions/runs/49975988979) passed. The [HTTPS/TLS-only deployment CI](https://github.com/WSIQ838/PBX/actions/runs/49976756603) passed. The [visual voicemail Docker validation](https://github.com/WSIQ838/PBX/actions/runs/49977177715) passed. The [one-time enrollment Docker validation](https://github.com/WSIQ838/PBX/actions/runs/49977538881) passed. The [offline full-volume recovery drill](https://github.com/WSIQ838/PBX/actions/runs/49978284835) passed. The [voicemail email Docker validation](https://github.com/WSIQ838/PBX/actions/runs/49978927298) passed (no real mail sent). The [outbound guardrail Docker validation](https://github.com/WSIQ838/PBX/actions/runs/49979286238) passed. The [dynamic queue](https://github.com/WSIQ838/PBX/actions/runs/50097075849) and [custom schedule](https://github.com/WSIQ838/PBX/actions/runs/50097701402) Docker revisions passed. The [recording Docker lab and recovery validation](https://github.com/WSIQ838/PBX/actions/runs/50100656484) passed. The [mandatory MFA](https://github.com/WSIQ838/PBX/actions/runs/50101192064) and [bulk onboarding](https://github.com/WSIQ838/PBX/actions/runs/50101977554) Docker checks passed. The [private WebRTC Docker handshake and DTLS endpoint check](https://github.com/WSIQ838/PBX/actions/runs/50104216841) passed. The [scheduled encrypted configuration archive Docker check](https://github.com/WSIQ838/PBX/actions/runs/50104670317) passed. The [messaging/PWA](https://github.com/WSIQ838/PBX/actions/runs/50105495455) and [aggregate queue reporting](https://github.com/WSIQ838/PBX/actions/runs/50105939586) Docker runs passed. The [queue supervisor Docker run](https://github.com/WSIQ838/PBX/actions/runs/50108071873) passed; [native voicemail management](https://github.com/WSIQ838/PBX/actions/runs/50109015618) passed; [historical CDR archive](https://github.com/WSIQ838/PBX/actions/runs/50110327176) passed. The [Windows desktop package](https://github.com/WSIQ838/PBX/actions/runs/50110844344) and [Windows preflight source/policy checks](https://github.com/WSIQ838/PBX/actions/runs/50111185701) passed; Windows runtime acceptance remains pending. [Recurring closure Docker validation](https://github.com/WSIQ838/PBX/actions/runs/50111693570) and the [isolated inbound messaging Docker lab](https://github.com/WSIQ838/PBX/actions/runs/50112500498) passed; Windows apply-helper parser checks passed ([CI](https://github.com/WSIQ838/PBX/actions/runs/50113546546)); [Runtime snapshot and controlled restart Docker validation](https://github.com/WSIQ838/PBX/actions/runs/50113546653) passed; [Directory, agent reporting and full Docker regression validation](https://github.com/WSIQ838/PBX/actions/runs/50115724049) passed; the isolated [outbound admission lab](https://github.com/WSIQ838/PBX/actions/runs/50115723565) passed, without endpoints or trunks. The [isolated internal SIP/RTP lab](https://github.com/WSIQ838/PBX/actions/runs/50163879214) passed authenticated registration, an internal echo call returning 60 matching synthetic PCMU RTP payloads, and deregistration without any provider trunk. The [extended two-party SIP lab](https://github.com/WSIQ838/PBX/actions/runs/50199121102) also passed direct dialing between independently digest-authenticated synthetic extensions, with 100 matching PCMU payloads in each direction, orderly call teardown and both registrations removed. See [isolated SIP lab](docs/internal-sip-lab.md). The [persistent daily queue history Docker regression](https://github.com/WSIQ838/PBX/actions/runs/50161055950) passed using synthetic events. The [conference participant controls Docker regression](https://github.com/WSIQ838/PBX/actions/runs/50159603449) passed, including the native Asterisk keypad menu inspection. Three desktop policy tests passed. None of this evidence confirms physical-phone or provider calls. The updated hosted conference profile validation checks Asterisk’s current END Marked (All)/(Any) labels; the initial loaded-profile check used an older CLI label and failed after verifying the host and participant dialplans. The [corrected core/secure/WebRTC Docker and shared directory regression](https://github.com/WSIQ838/PBX/actions/runs/50201090044) passed. All eight workflows passed at revision `dff3430634`, including [core/secure/WebRTC regression](https://github.com/WSIQ838/PBX/actions/runs/50201548408), [Windows package and signing guard](https://github.com/WSIQ838/PBX/actions/runs/50201548364), [SIP/RTP](https://github.com/WSIQ838/PBX/actions/runs/50201548278), [inbox](https://github.com/WSIQ838/PBX/actions/runs/50201548289), [admission](https://github.com/WSIQ838/PBX/actions/runs/50201548307), [Windows policy](https://github.com/WSIQ838/PBX/actions/runs/50201548361), [dependency](https://github.com/WSIQ838/PBX/actions/runs/50201548251), and [image](https://github.com/WSIQ838/PBX/actions/runs/50201548230) checks.

Security/release engineering now includes a dedicated advisory scan workflow for Python and both npm dependency trees. See [security and release checks](docs/security-release.md); the [first audit](https://github.com/WSIQ838/PBX/actions/runs/50159924319) passed Python and browser phone, but desktop packaging dependencies had 12 moderate and 1 high affected package. The legacy builder tree has been removed in favor of a direct NSIS package compiled from the locked Electron runtime; the [replacement dependency audit](https://github.com/WSIQ838/PBX/actions/runs/50161718873) passed all three jobs; the [direct NSIS Windows package workflow](https://github.com/WSIQ838/PBX/actions/runs/50162043068) passed its checksum and disposable per-user install/uninstall checks, including preservation of an unowned file. Runtime calling and code-signing remain unverified. Image/OS scanning and release review remain required.

Container release validation now includes a separate checksum-pinned Trivy Linux image scan for the backend (also used by the inbox) and Asterisk: exact built image IDs, CycloneDX SBOMs, OS/library vulnerability reports, a strict HIGH/CRITICAL and evidence-completeness gate, and 14-day CI artifacts. Base image tags can change; reports apply only to the scanned image IDs. Docker builds copy only required runtime files and exclude common local artifact/secret patterns. The [initial image scan](https://github.com/WSIQ838/PBX/actions/runs/50196895594) produced both reports and correctly blocked release: 60 HIGH rows in the backend and 10 in Asterisk (no CRITICAL findings). Counts are advisory-package rows, not unique vulnerabilities. The next revision uses the official Python 3.12/Alpine 3.24 runtime for the backend (same numeric user and volume layout), requires binary Python wheels, and applies signed Alpine stable-branch OS upgrades in both final images; the [replacement image scan](https://github.com/WSIQ838/PBX/actions/runs/50197494998) passed both HIGH/CRITICAL gates, with Asterisk zero rows and backend five MEDIUM and one LOW row. Full Docker regression remains required for each subsequent release candidate. The [Alpine runtime core/secure/WebRTC build](https://github.com/WSIQ838/PBX/actions/runs/50197494954) passed. The six lower-severity rows were from pip 25.0.1; checksum-pinned pip 26.2.2 eliminated those rows but [the next scan](https://github.com/WSIQ838/PBX/actions/runs/50197887468) found five HIGH advisories in pip-vendored libraries. Consequently pip and its bundled ensurepip bootstrap are now removed from the final backend runtime after dependency installation and validation (no runtime package management is needed). The [final-runtime re-scan](https://github.com/WSIQ838/PBX/actions/runs/50198169186) passed with zero reported advisory rows across both images. The inbox CI now verifies the read-only mount flags and actual rejected kernel write rather than shell permission heuristics ([CI passed](https://github.com/WSIQ838/PBX/actions/runs/50198169103)). The [repeat image scan at the two-party lab revision](https://github.com/WSIQ838/PBX/actions/runs/50199121089) again reported zero advisory rows for both runtime image IDs. The [repeat scan after hosted conferences and shared directory](https://github.com/WSIQ838/PBX/actions/runs/50201548230) again found zero advisory rows at revision `dff3430634`. No findings were suppressed. See [security and release checks](docs/security-release.md).

An optional offline **signed audit checkpoint** exporter uses Ed25519, a protected operator-held private key and a network-disabled one-shot container reading the state volume as read-only. It signs at most the 1,000 retained audit rows with deployment identity and revision; independent verification and overlapping-checkpoint comparison detect modified or prematurely removed previously signed rows. It is not an immutable database or a remote logging service. See [signed audit checkpoints](docs/audit-checkpoints.md). The [native Docker signer checkpoint/overlap/tamper rejection step passed](https://github.com/WSIQ838/PBX/actions/runs/50198658354).

The new opt-in **Conference moderation** page shows live approved room counts and admission state to administrators and operations monitors. Administrators may lock or unlock only existing enabled rooms, with confirmation, fresh revision/boot checks and verified engine receipts. No participant identities, audio, recording or command interface are exposed. Optional members-only rooms require direct dialing from an explicitly allowed authenticated extension and a PIN; common destinations, carrier DIDs, IVRs, schedules and transfers cannot enter restricted rooms. The native lock/unlock step [passed in CI](https://github.com/WSIQ838/PBX/actions/runs/50196375214); the [member ACL loaded-dialplan regression passed](https://github.com/WSIQ838/PBX/actions/runs/50197272922). Members-only rooms can now optionally assign a subset of approved extensions as meeting hosts, with a distinct redacted host PIN. Attendees wait for a host and leave when the last host departs. Optional local-time weekly admission windows (including overnight) apply to new direct calls by both roles; they do not terminate an ongoing meeting. Native profile/dialplan validation is included in CI; actual host/attendee PIN, waiting audio and media lifecycle acceptance remains pending. See [conference moderation](docs/conference-moderation.md).

The one-time HTTPS enrollment service now includes a documented Grandstream GXP21xx account-1 XML lab template with exact MAC filename matching, required TLS/SRTP and no changes to firmware or trust settings. The [Grandstream/full Docker regression](https://github.com/WSIQ838/PBX/actions/runs/50164832719) passed, together with the other six CI workflows at that revision. Physical firmware interoperability remains pending. See [phone setup](docs/phone-setup.md).

Assigned extension users also have a private, persistent, searchable external address book (up to 100 entries, version-checked updates, no routing or dialing permissions). The separate organization-wide shared directory supports up to 500 approved business contacts, administrator-only version-checked edits and read-only access by enabled assigned extension users. Shared contacts are covered by encrypted configuration archives; restoring an older archive clears the shared directory. No call/SMS authorization is created. See [accounts and personal contacts](docs/accounts.md).

An offline [carrier usage comparison utility](docs/carrier-reconciliation.md) compares operator-normalized answered outbound CDR CSVs for a selected trunk/account, reports exact decimal charges and unique timestamp/destination candidate pairs, flags ambiguous/missing/duration-review rows and never logs in to the provider or changes call/spend permissions. It is not full carrier billing reconciliation.

The read-only Windows monitoring probe returns a JSON status with core/optional service readiness, deployment status and channel counts, plus meaningful monitoring exit codes. See [Windows health monitoring](docs/health-monitoring.md). The [Windows source and policy checks](https://github.com/WSIQ838/PBX/actions/runs/50162945166) passed; actual Windows PBX-host probe acceptance is pending. The optional [local health metrics adapter](docs/health-monitoring.md#independent-metrics-collection-optional-local-export) converts validated host health JSON to a bounded Prometheus textfile for independently managed monitoring. No collector, alert destination or automatic remediation is installed.

The queue analytics page also supports opt-in daily aggregate history; it begins at policy application, is retained for 30 UTC calendar days, and marks detected stream/policy discontinuities rather than reprocessing old logs. See [queue history](docs/queue-history.md).

**Live internal calls:** Administrators can opt in approved internal extensions, refresh eligible two-party direct-call status, and request a disconnect with a verified native receipt. Operations monitors have read-only access. The feature excludes carrier and service calls, transfers, parking and recording, and does not expose audio or a remote command interface. See [live call management](docs/live-call-management.md).

**Still under development:** additional vendor phone templates and automation, production number normalization, provider spend controls, multi-engine limits and carrier fraud monitoring, additional country/region-specific holiday calendars, multi-lot/external-call parking, call listening/whisper/barge, live SMTP delivery and native voicemail-management acceptance, production recording workflows and legal/policy acceptance, centralized identity provider integration and tamper-resistant auditing, production remote HTTPS, secure carrier/SBC support, browser media/installed-app verification, background/native SIP and mobile clients, Windows desktop runtime, remote WebRTC/TURN, live inbound messaging, MMS retrieval and live SMS/MMS delivery, scheduled full-volume disaster recovery and Windows restore drills, full vendor-specific migration, emergency-calling integration, and production acceptance. See the linked roadmap rather than treating this development snapshot as completed software.

## Included in milestone 1

- Docker Compose definition for the administration API and Asterisk engine.
- PowerShell bootstrap with a cryptographically random administration token.
- Original local web console: token sign-in, configuration dashboard, extensions, one SIP trunk, inbound destinations, per-extension exact-number outbound permissions, config generation.
- Real Asterisk PJSIP and dialplan configuration generation; a manual engine restart is required to load the snapshot.
- Voxtelesys-compatible registration/IP-authentication configuration model with operator-supplied settings. Provider interoperability is pending.
- Validation, local persistent database, revision checks and redacted credential responses.
- Named Docker volumes for database, generated config, Asterisk state and spool.

## Core PBX services (milestone 2 implementation)

The administration console now supports opt-in internal DTMF feature-code transfers, an internal echo test (*43), ring groups, static and dynamically joined call queues, numeric voicemail PINs, PIN-protected conferences, DTMF auto attendants with validated custom WAV greetings, weekly/custom daytime and overnight business-hours schedules with dated, fixed annual and recurring weekday closure overrides, recent completed-call history, multiple isolated SIP trunks with explicit exact-number failover, one-step draft rollback, configuration activity history and periodic read-only engine status. All use the same transactional configuration and explicit generate/restart workflow.

- Call parking is disabled by default. Authorize at least two phones in **Call parking**. Direct internal calls between members with transfer disabled support #72 parking; members can retrieve spaces 701–710. Timeout routes directly to a selected member for 25 seconds, then disconnects. Pickup uses *8 from extensions assigned the same nonzero group (0 disables). See [parking and pickup test plan](docs/parking.md) for privacy boundaries and test steps.
- Direct phone calls support an adjustable ring duration, unconditional/unanswered forwarding to another existing phone extension and DND. DND excludes group and queue members, while group/queue dialing intentionally bypasses per-phone forwarding. Forwarding loops and external forwarding are rejected.
- For enabled phone extensions, direct extension calls can use #1 (blind transfer) or *2 (attended transfer) to internal destinations only; native SIP REFER stays disabled. Group/queue/external outbound transfer permissions are not enabled; verify actual transfer behavior before production.
- Business-hour intervals use inclusive minute bounds, preserving existing schedule behavior. An overnight shift (e.g. Friday 22:00–Saturday 06:00) belongs to its starting weekday. Exact local calendar closure dates and fixed annual month-day closures override both daytime and overnight windows. Custom shifts support individually selected weekdays and multiple intervals per day; empty custom mode is closed all week. Recurring first–fourth or last weekday-of-month closures are configurable, including February leap-year handling. Observed-day and country-specific public holidays are not inferred. See [business hours](docs/business-hours.md).
- Queue administration supports optional agent self-pause/resume using *45 + queue extension and *46 + queue extension, plus optional login/logout using *47 and *48 + queue extension (own membership only), per-member penalties, maximum waiting callers, after-call wrap-up, and bounded read-only runtime status and opt-in administrator queue supervision. [Queue administration and test procedure](docs/queues.md).
- Assign each service a unique 3–4 digit extension. Members are existing phone extensions; routing references are validated. Group/queue fallbacks are phone extensions, menus can target extensions/groups/queues/conferences, and schedules may also target a menu. Cyclic service chains are rejected.
- Enable mailbox service on an existing phone, then dial *97 from that phone with its PIN. PIN changes are managed in the admin console. Voicemail is stored in the existing Asterisk spool volume. Opt in to visual voicemail per mailbox to let its assigned named extension user preview the latest ten supported Inbox/Old WAV messages via a limited read-only mirror. When separately enabled, the assigned user can mark supported messages read/unread or confirm deletion via Asterisk native message-ID operations. Otherwise use *97. Optional mailbox email notifications and opt-in WAV attachments use a separately configured TLS SMTP relay; see [visual voicemail](docs/voicemail.md) and [voicemail email](docs/voicemail-email.md).
- Select a bundled lab prompt or upload a mono, 8 kHz, 16-bit PCM WAV file (maximum 60 seconds, 60 unique recordings). The server canonicalizes audio; only validated WAVs are copied into the generated configuration. A missing/invalid digit goes to its fallback. The console can record a greeting with browser microphone permission, convert to mono 8 kHz PCM, preview locally and upload. Preview of saved greetings is authenticated. Removal is blocked by current or previous draft references; generated copies are retained until snapshot replacement. Browser microphone behavior still requires testing; TTS remains unimplemented. See [greeting management](docs/greetings.md).
- Inbound DIDs are scoped per trunk and may target a service number; outbound exact-destination permissions belong only to individual phone extensions. An optional second trunk may be selected for CHANUNAVAIL only, using its own authorized caller ID. Each test permission has an always/scheduled/disabled mode and a connected-call limit (30–3600 seconds; default 300, including upgraded existing test routes). See [outbound guardrails](docs/outbound.md). Inbound carrier source networks must not overlap across trunks; provider-side verification/spend limits remain mandatory. No general dialing or emergency calling enabled.
- Call history uses a dedicated Docker volume, mounted read-only on the admin service. It displays up to 200 recent CDR rows, with source/destination substring, disposition and UTC date filters, summary counts and an audited CSV export of the same bounded sample. Multiple records can describe one call; this is not a live channel monitor or billing ledger. An optional persistent archive adds historical reporting, retention and export; see [historical reporting](docs/call-archive.md). The separate [internal recording feature](docs/recordings.md) provides bounded administrator-only playback, not a billing or monitoring system. CSV text that could be evaluated as a formula is prefixed with an apostrophe. Treat call data, CSV files and PINs as sensitive and restrict admin to localhost.
- Internal recording is disabled by default. An administrator may approve at least two no-pickup-group phones, select an uploaded spoken recording notice, and explicitly enable *49 + approved destination calls. Normal calls, external routes, groups and queues are not recorded. A notice and periodic beeps are configured; actual behavior requires approved lab call testing. Completed audio expires by age and fixed quota, and only administrators can preview it. See [call recordings](docs/recordings.md).
- Old saved configurations can load unchanged; new collections default to empty. Rebuild both services, regenerate a complete snapshot, and restart Asterisk only in a maintenance window. Do not delete named volumes.

This is an implementation milestone; verify the Docker CI result and complete the controlled call-service tests in [Core services test plan](docs/core-services.md) before using it. See the remaining [roadmap](docs/roadmap.md).

## Named user accounts and extension portal

Sign in locally using the existing recovery token, then open **User accounts** to create named accounts. Choose an administrator, an operations monitor (read-only engine status and call history), or an extension user (only their assigned extension preferences and the internal phone directory). A user cannot modify SIP credentials, carrier routes, other extensions, or apply configuration. Department names are labels, not tenant isolation. Only one enabled user account can be assigned to an extension; disable or reassign that user before removing its extension.

Named accounts sign in with a password (14+ characters, salted scrypt), receive a random session token stored only as a hash server-side, and can enable TOTP in **My security**. Sessions expire after 30 minutes idle or 8 hours absolute, and are revoked by logout or account/password/MFA changes. Sign-in and MFA attempts are throttled locally. Set `PBX_MFA_POLICY=privileged` or `all` in the local environment to require named accounts to enroll before accessing their role-protected routes. The default is `optional`; privileged covers named administrators and operations monitors. Recreate the admin service to apply this host-side setting. The local recovery token remains an independent administrator credential and is the only way to reset lost MFA. Guard it separately. Account and configuration activity records name the actor and, where relevant, the subject; the audit log is not immutable.

The personal portal has an opt-in browser phone in the separate [private WebRTC lab](docs/webphone.md). It does not yet provide online presence or remote administration. Web voicemail management is separately opt-in. Personal preferences are draft revisions; an administrator must generate/apply them. See [account administration](docs/accounts.md).

## Browser app and messaging

See the [private WebRTC and installable web app guide](docs/webphone.md) and [Voxtelesys SMS/MMS guide](docs/messaging.md). The messaging overlay defaults to preview, and the browser phone uses a separate private lab mode. No live provider activity is enabled by the default deployment.

## Bulk extension onboarding

In **Extensions**, paste or select a UTF-8 CSV with exactly `extension,name`. Preview the new extension list, then explicitly create it in a single revision-checked draft. This never overwrites existing phones and generates new random SIP passwords, available once to the initiating administrator. Save them securely within 90 seconds. No carrier credentials, routes or old passwords are imported. A standalone offline converter prepares the approved phone number and display name columns from a local 3CX/FreePBX or other CSV export using explicitly selected headers, without copying other columns or overwriting an existing output. See [CSV migration and onboarding](docs/onboarding.md) and the [3CX/FreePBX migration and rollback runbook](docs/migration-cutover.md).

## Phone setup

Administrators can select an extension in **Phone setup** to view its manual SIP account details and explicitly rotate its password to a server-generated random secret. Rotation increments the saved revision and returns the new credential only in the immediate response; the console clears it after 90 seconds or navigation. The old credential remains active until the snapshot is generated and the engine is restarted. The extension user's personal portal shows connection settings without credentials. The internal TLS-only overlay also supports one-time HTTPS enrollment for a generic JSON profile and initial account-1 Yealink V73 CFG and Grandstream GXP21xx XML lab templates, with hashed tokens, ten-minute expiry, revision binding and explicit revocation. Device compatibility must be tested; broader vendor profiles, DHCP discovery and automatic certificate enrollment remain open. See [phone setup](docs/phone-setup.md).

## Encrypted configuration backup

The local recovery-token administrator can export a portable, password-protected configuration archive containing the saved draft, named account records (including MFA enrollment), SIP/PIN credentials, shared business directory and custom greetings. Archives use authenticated encryption; restore checks the revision and archive integrity, revokes named sessions and creates a new draft without generating or restarting Asterisk. Keep the passphrase separate and store the archive securely. Full offline volume recovery is separately available through the [volume recovery helper](docs/volume-recovery.md); host settings/keys, full-volume scheduled backups and real Windows restore drills remain open. Optional scheduled encrypted configuration archives are described in the backup guide. See [backup and recovery](docs/backup.md) for exact scope and recovery instructions.

## Offline volume recovery

The independent `recovery.ps1` script refuses a source with active containers or a populated restore target. It archives the seven PBX named volumes with streaming authenticated encryption and restores only into fresh volumes, revoking copied sessions/enrollment tokens and withholding restored telemetry until regenerated. Host .env settings, TLS keys, SMTP password files, firewall and provider account data require separate protected recovery. See [offline volume recovery](docs/volume-recovery.md).

## Optional encrypted internal lab

The separate [secure deployment overlay](docs/secure-deployment.md) replaces the HTTP admin/SIP UDP host ports with HTTPS and SIP TLS, requires SDES-SRTP for phones, and refuses mismatched snapshots. It requires trusted operator-provided certificates, Compose v2.24.4+, a separate lab project and no carrier trunks. It does not automatically expose services, enroll certificates, validate actual encrypted calls or support secure carrier calls yet.

## Local outbound admission safeguards

Existing authorized exact-number routes now also use configurable global/per-extension concurrent channel limits, persisted per-extension UTC daily admission caps and minimum attempt spacing. Defaults are 3 global, 1 per extension, 10 per day and 30 seconds between admissions. These are single-engine lab controls, not provider spending limits. See [outbound guardrails](docs/outbound.md).

## Personal directory

The named extension portal includes searchable internal contacts and private favorites stored with the account. Extension presence sharing is opt-in; only coarse idle/busy/unavailable states from a fresh matching startup snapshot are shown. It exposes no call party, contact IP or device identifier. See [account and portal guide](docs/accounts.md).

## Controlled application of generated configuration

Saved, generated and running configurations are separate. The [deployment guide](docs/deployment-apply.md) explains the optional PowerShell apply helper, maintenance-window confirmation and exact startup status. No live deployment is performed automatically.

## Optional inbound messaging lab

The separate [Voxtelesys inbound receiver](docs/inbound-messaging.md) uses its own loopback-only container, network, token, and inbox volume. The admin sees approved test messages only. Media URLs are never retained or fetched. Public HTTPS ingress, provider configuration, MMS retrieval and production validation remain outstanding.

## Optional Windows desktop phone

The separate [Windows desktop client](docs/desktop-client.md) packages the existing foreground HTTPS WebRTC portal with a locked-down launcher. The dedicated [Windows build workflow](https://github.com/WSIQ838/PBX/actions/runs/50110844344) built an unsigned x64 installer; it is not a signed release and does not implement background ringing or independent native SIP.

## Windows quick start

Prerequisites: Windows with supported Docker Desktop, virtualization enabled, Docker Desktop running Linux containers (WSL 2 recommended), Git and PowerShell. Windows Server installations need a different supported Docker host arrangement; use a Linux VM for Docker Engine instead of assuming Docker Desktop is supported on Windows Server.

Use a dedicated lab host when possible. Existing software including 3CX/FreePBX or another container may already use SIP port 5060, audio ports or the admin port. The installer checks the resolved base Compose host bindings for existing TCP/UDP listeners, Windows reserved port ranges and local IPv4 assignments before creating or recreating services. It identifies conflicting process IDs/names when available and never stops other services. It does not modify your router, Windows firewall, existing PBX or trunk account. After .env is initialized, run `.\preflight.ps1` separately to check ports without starting the stack. Windows preflight source/policy CI passed; actual host acceptance remains pending.

```powershell
git clone https://github.com/WSIQ838/PBX.git
cd PBX
.\install.ps1
```

If local policy prohibits running unsigned scripts, review the script and use your organization's approved execution process. Do not weaken machine-wide execution policy.

Open **http://127.0.0.1:8085** on the Windows Docker host. The setup creates a random token inside `.env` on first run; read it privately and use it to sign in. Never paste it or provider credentials into GitHub issues, screenshots or public discussions.

```powershell
docker compose ps
docker compose logs --tail 50 admin
docker compose logs --tail 50 asterisk
```

The default is deliberately local-only (both web admin and published SIP/RTP ports). See [lab deployment](docs/windows-lab.md) before any LAN or carrier test.

## First internal call

1. In the console create extensions 101 and 102 with different strong passwords (use the provided generator). Save passwords privately.
2. Open Deployment and generate the configuration snapshot.
3. Restart Asterisk from the repo folder **while no calls are active**:

```powershell
docker compose restart asterisk
docker compose exec asterisk asterisk -rx "pjsip show endpoints"
docker compose exec asterisk asterisk -rx "dialplan show phone-101"
```

4. Configure two SIP softphone clients on the **same** host with accounts 101 and 102, their passwords, UDP, server 127.0.0.1, port 5060 (or the configured port). Do not reuse your production service's extension credentials. For remote LAN clients, follow the network guide.
5. Check `pjsip show contacts`, then dial 102 from 101. Confirm bidirectional audio. Repeat in the reverse direction.

Do not proceed to Voxtelesys until this succeeds. The exact configuration model and lab acceptance sequence are in [Windows lab instructions](docs/windows-lab.md).

## Security / data

The public repository contains no actual SIP account details or operational credentials. `.env` is ignored. Both the state volume and generated config volume **contain sensitive SIP passwords** (needed for interoperability). The local database is permission-restricted, not encrypted; keep disk encryption/physical security in place and do not share these volumes or Docker access. The single previous saved recovery point and previous generated snapshot may retain old credentials. Restoring creates a new draft revision and may reintroduce revoked credentials; review before generating. The capped configuration audit records save/generate/restore and account actions with the named actor (or local recovery token), not secrets; it is not tamper-resistant. Account TOTP secrets are stored in the protected local SQLite state. The token is visible to authorized Docker administrators through container configuration. Rotate it by replacing the token in `.env` with a strong random value and recreating the admin container.

The engine freezes generated config and assets in a private startup copy. The [controlled apply helper and snapshot status](docs/deployment-apply.md) verify the exact startup identity without automatic web-triggered restarts. The console now provides a periodic read-only Asterisk status report (uptime, channels, SIP endpoints, contacts and registrations). It does not provide general live application confirmation, active-call controls or streaming events. Opt-in constrained queue membership controls are separate. The engine writes to a separate telemetry volume, read-only for the admin container. A successful configuration save/generation only confirms the corresponding local action. The default phase uses loopback-only HTTP; the optional internal secure overlay serves HTTPS and TLS/SRTP instead. Do not publish the admin, Asterisk management interfaces or database to the internet. SIP and audio are unencrypted in the default lab; the secure overlay is a separate internal-only mode with live encrypted call validation outstanding. This is a test lab, not a hardened service.

```powershell
docker compose down    # stops the lab, retains named volumes
```

Never add `-v` unless you have intentionally backed up and intend to erase all local PBX state. Encrypted configuration and offline full-volume recovery are available. Scheduled backup automation and Windows restore drills remain open.

## Test status

Previous 0.1.0 local source tests: 16 automated tests exercised auth boundaries, secret redaction, input validation, provider source scoping, route constraints, persistence, optimistic concurrency, and snapshot generation. JavaScript syntax and Compose YAML were checked. The [GitHub Actions Linux Docker smoke test](https://github.com/WSIQ838/PBX/actions/runs/49966403601) passed on commit 69ce5fc: both images built, both containers started, the API saved and generated a test snapshot, and Asterisk loaded test endpoint 101 and its route to endpoint 102. The owner confirmed the original foundation starts on Windows and loaded extensions 100 and 101; the 0.2.0 upgrade, actual SIP registration, Voxtelesys and bidirectional audio remain **unverified**.

To run source tests from a Python 3.12 environment:

```sh
python -m pip install -r backend/requirements.txt httpx==0.28.1
python -m unittest discover -s tests -v
node --check backend/static/app.js
node tests/test_greeting_audio.js
```

## Development decisions

The Windows desktop installer now has an explicit [operator-managed Authenticode signing helper](docs/desktop-client.md#operator-managed-authenticode-signing-release-preparation) that verifies the reviewed unsigned artifact hash, uses an approved local certificate and timestamp service, and validates a separately signed copy without publishing it. No signing certificate is present in CI; production signing and runtime acceptance remain pending.

This first milestone deliberately uses SQLite and a dependency-free web frontend instead of PostgreSQL and React so the single-host foundation can be exercised before adding services. The intended production platform remains modular; these are not necessarily the final technologies. No commercial or open-source license for the custom project has been selected by the owner yet. Asterisk and container packages remain subject to their own licenses; review obligations before redistributing built images.

See [roadmap](docs/roadmap.md).

## References

- [Asterisk PJSIP configuration examples](https://docs.asterisk.org/Configuration/Channel-Drivers/SIP/Configuring-res_pjsip/res_pjsip-Configuration-Examples/)
- [Asterisk NAT configuration](https://docs.asterisk.org/Configuration/Channel-Drivers/SIP/Configuring-res_pjsip/Configuring-res_pjsip-to-work-through-NAT/)
- [Docker Desktop networking](https://docs.docker.com/desktop/features/networking/)
- [Voxtelesys PJSIP IP-authentication setup](https://voxtelesys.com/tutorial/free-pbx-ip-auth-sip-trunk-setup)

