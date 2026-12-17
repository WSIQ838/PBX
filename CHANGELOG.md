# Changelog

Development updates are listed here and summarized in [README.md](README.md). See [roadmap](docs/roadmap.md) for remaining scope. An entry marked Added describes implemented code, not live hardware verification or production readiness.

## 0.2.0 — Unreleased development branch (December 16–17, 2026)

### Added
- Mandatory bounded local outbound admission policy for exact approved routes: atomic channel-group admission with Asterisk mutex, global and per-extension concurrency, AstDB-persisted per-extension UTC daily cap and minimum attempt gap. Denies on failed required checks, one admission for primary/failover. Conservative defaults 3/1/10/30 seconds; not a carrier spend limit.
- Opt-in per-agent aggregate queue analytics (connected/completed/unanswered ring counts and average sampled wait/talk) for assigned members, scoped from private startup policy and current draft; no call IDs or caller detail, bounded to 250 agent/queue pairs.
- Searchable internal phone directory, account-private persisted favorites, optional extension/user-controlled coarse presence based only on fresh matching engine startup telemetry; no device IPs or call-party information.
- Engine startup snapshot isolation: atomically stage generated files/assets into an engine-owned private directory, bind greeting/voicemail/recording policy to the running copy, report exact startup identity and provide a maintenance-window Windows apply helper checking revision, active calls, confirmation and startup match. No automatic rollback or live calling.
- Separate opt-in Voxtelesys MO inbound test gateway with independent bearer secret, isolated loopback listener/network, strict payload and recipient/sender allowlists, bounded deduplicated read-only administrator inbox, retention and audited viewer access. Attachment count only; no downloads or automatic reply.
- Configurable recurring first through fourth or last weekday of a month closures, local timezone and leap-century handling for February, overriding all weekly shifts. No observed-holiday assumptions.
- Non-mutating Windows Docker installer preflight with exact resolved Compose IPv4 TCP/UDP host ports, existing matching project port recognition, active process diagnostics, reserved range checks and PowerShell source/policy CI. Does not stop any other PBX.
- Windows desktop client source and unsigned x64 NSIS packaging workflow: HTTPS-only selected origin, ephemeral session, sandboxed portal without local IPC, restricted microphone permission and blocked popups/downloads. Foreground web phone only.
- Optional persistent bounded CDR reporting archive, incremental offset checkpoints, deduplication, age/count pruning, paginated filters, daily UTC summary and audited formula-safe bounded CSV export. Original engine CSV untouched.
- Opt-in assigned-user voicemail read/unread and permanent deletion via native Asterisk message-ID operations, exact source hash/unique-ID validation, bounded boot/revision requests and actor auditing; no API spool writes.
- Opt-in administrator queue supervisor with assigned-agent pause/resume and dynamic login/logout, fixed CLI operation allowlist, expiry and boot/snapshot checks, independent membership verification, actor audit, and read-only operator view. No network management port or monitoring of live call audio.
- Bounded aggregate Asterisk queue event analytics (entry, connection, completion, abandon, timeout, empty/key exit, unanswered ring and wait/talk averages), refreshed via non-secret telemetry JSON and visible only to administrators/operators. No caller IDs or remote supervision controls.
- Voxtelesys v2 outbound SMS/MMS test adapter and admin preview UI with approved sender/recipients/media, bearer token file, persistent request IDs and attempt throttling, explicit live overlay and scoped status retrieval. No live requests during testing.
- Installable HTTPS web app manifest and locally generated icons, network-only service worker and a generic offline message; foreground browser app only, no native or background telephony.
- Opt-in scheduled encrypted configuration archives with a protected separate secret file, shared manual-operation lock, configurable interval/retention, atomic file publication, recovery-only status and Docker CI verification. Full-volume scheduling remains open.
- Private WebRTC lab with HTTPS/WSS and mandatory DTLS-SRTP, scoped revision-bound user phone profiles, SIP.js client registration, internal dial/answer/decline/hangup/hold/mute/DTMF, fixed private ICE mapping and isolated WSS handshake CI. No carrier or emergency calls.
- Bulk CSV onboarding for new phone extensions, validation-only preview, whole-draft collision checks, optimistic revision and transactional commit, random SIP passwords disclosed once, masked credential panel and explicit formula-safe CSV export. No existing extension or carrier route is overwritten.
- Host-configured named-account MFA policy (optional, privileged roles or all accounts), pre-enrollment session restriction to identity/logout/setup, mandatory reauthentication after enrollment/reset, recovery-token exemption and explicit setup-only screen.
- Opt-in recorded internal direct calls using exact *49 + approved extension dial codes; required content-addressed spoken notice, separate start-of-engine notice copy, no automatic carrier/group/queue recording, bounded recording duration and age/count/byte retention, protected finalized audio mirror, scoped admin playback and actor audit.
- Custom per-day weekly business-hour shifts (including split shifts and overnight continuation), explicit all-week closure via empty custom mode, and validated fixed annual month-day closures alongside existing exact-date overrides.
- Optional dynamic queue membership with exact assigned-agent login/logout feature codes, default logged-out state at engine restart, DND exclusion, configured penalties, scoped personal portal code list and existing unavailable-agent fallback.
- Exact outbound test-route mode (always, weekly schedule or disabled), timezone-aware daytime/overnight authorization, bounded connected-call duration (300 seconds default, including existing test permissions), and Asterisk-local forwarding-request suppression on primary/failover legs.
- Optional voicemail email notifications via explicitly configured authenticated SMTP with certificate-verified STARTTLS or implicit TLS, a generated mailbox-recipient allowlist and separately opted-in bounded PCM WAV attachments. No relay is enabled by default.
- Offline all-volume encrypted recovery helper for Windows/Docker, authenticated streaming archive, fresh-project-only restore, SQLite integrity verification and restored session/enrollment revocation.
- HTTPS-only one-time device enrollment from a matching generated TLS/SRTP snapshot, digest-only expiring token with revocation, generic JSON profile and documented Yealink V73 account-1 template.
- Opt-in visual voicemail preview for the assigned extension user, bounded isolated read-only mirror of eligible Inbox/Old WAV messages, stale/integrity checks and scoped audio streaming. Originals stay in the Asterisk spool.
- Optional separate HTTPS/TLS-only internal lab with read-only operator certificate mounts, mandatory SDES-SRTP, SIP UDP port removal, snapshot mode checks and dedicated TLS handshake CI. Carrier trunks are deliberately rejected in this mode.
- Browser greeting capture and local resampling to telephony WAV, authenticated library preview, audited upload/removal with current and prior draft reference protection and JavaScript PCM encoding checks.
- Manual SIP endpoint setup wizard and personal connection profile; administrator-only revision-checked server-generated password rotation with one-response disclosure, UI clearing and actor/extension audit.
- Queue member priority, capacity and wrap-up settings; exact phone-specific pause/resume feature codes, scoped personal portal code listing, bounded queue runtime telemetry and empty/unavailable fallback.
- Opt-in single shared internal parking lot (#72, retrieval spaces 701–710), safe configured member timeout, scoped numeric group pickup (*8), validation against number collisions and mixed parking/pickup permissions.
- Recovery-token-only portable configuration backup with AES-256-GCM authenticated encryption, scrypt-derived key, validated greeting assets, account/MFA recovery, session revocation and revision-checked draft restore (never an engine apply).
- Named admin, operations-monitor and extension-user accounts with department labels, explicit server-side permissions, salted scrypt password verification, hashed opaque sessions, time limits and revocation.
- Optional authenticator-app TOTP MFA with setup expiration, replay protection, throttled attempts, and local recovery-token reset.
- Scoped extension self-service portal and internal phone directory; user-attributed configuration/activity history and extension assignment safeguards.
- Per-extension ring duration, do-not-disturb, always/unanswered call forwarding to existing internal extensions, forwarding cycle validation.
- Optional internal DTMF transfer feature codes (#1 blind, *2 attended) for direct calls; *43 echo test.
- Parallel/sequential ring groups, static call queues, configured distribution and timeout/fallback behavior.
- DTMF auto attendants (IVR), timeouts and invalid-digit fallback, prompt selection and an authenticated custom WAV greeting library (canonical 8 kHz mono PCM, 60 seconds max).
- PIN-protected extension mailboxes and conferences; voicemail retrieval with *97; bounded conference capacity.
- Weekly daytime and overnight business-hours routing with timezone, exact dated closure overrides and open/closed destinations.
- Multiple SIP trunks with isolated inbound contexts, non-overlapping provider source networks, selected exact outbound routes and opt-in failover only on unavailable channels.
- Recent completed-call CDR history, isolated read-only call-history volume, bounded filters/record summaries and audited CSV export with spreadsheet formula protection.
- Periodic engine status for Asterisk uptime, channels, endpoints, contacts and outbound registrations, with stale reports clearly marked.
- One-step previous configuration draft restoration; bounded activity history for save, generate and restore.
- Additional admin console screens for all features above.
- Backward-compatible configuration collections and retained SQLite state; no volume reset required.
- Expanded test suite and Linux Docker workflow that validates generated service configuration, greeting asset accessibility and engine telemetry.

### Security / limitations
- No public admin exposure; localhost plaintext HTTP with named accounts and recovery-token authentication remains the development default.
- Default SIP/RTP is still unencrypted; an independent TLS/SRTP internal-only mode is available but real encrypted calls remain unverified. Native SIP REFER and external transfers remain disabled; transfer behavior must be verified on actual calls.
- Outbound routes still permit only individually configured exact North American test numbers; no wildcard paid routes, full E911, or production carrier claim.
- Previous draft and generated recovery snapshots may contain old credentials. Protect all volumes and backups.
- CDR/engine status are administrative diagnostics, not authoritative billing or live call control.
- Scheduled full-volume backup automation and Windows restore drills, carrier templates, additional provisioning templates, live SMTP relay validation, live voicemail management, persistent per-agent queue analytics, production recording consent/retention acceptance, centralized identity provider integration, secure carrier/SBC, remote clients and emergency-calling integration remain open.

### Verification
- 100 local source and API tests passed plus JavaScript PCM encoding and three browser phone controller checks; JavaScript/shell syntax and YAML parsing checked.
- [Linux Docker smoke check of the forwarding milestone](https://github.com/WSIQ838/PBX/actions/runs/49971996055) passed. [Named-account Docker smoke check](https://github.com/WSIQ838/PBX/actions/runs/49972942634) passed. [Encrypted-backup Docker smoke check](https://github.com/WSIQ838/PBX/actions/runs/49973707775) passed. [Overnight schedule Docker check](https://github.com/WSIQ838/PBX/actions/runs/49973892185) and [filtered CDR Docker check](https://github.com/WSIQ838/PBX/actions/runs/49974124115) passed. [Parking/pickup Docker check](https://github.com/WSIQ838/PBX/actions/runs/49974867511) passed. [Queue administration Docker check](https://github.com/WSIQ838/PBX/actions/runs/49975195343) passed. [Phone setup Docker check](https://github.com/WSIQ838/PBX/actions/runs/49975566883) passed. [Greeting management Docker check](https://github.com/WSIQ838/PBX/actions/runs/49975988979) passed. [HTTPS/TLS-only Docker validation](https://github.com/WSIQ838/PBX/actions/runs/49976756603) passed. [Visual voicemail Docker validation](https://github.com/WSIQ838/PBX/actions/runs/49977177715) passed. [One-time HTTPS enrollment Docker validation](https://github.com/WSIQ838/PBX/actions/runs/49977538881) passed. The [offline encrypted recovery drill](https://github.com/WSIQ838/PBX/actions/runs/49978284835) passed. The [voicemail email Docker validation](https://github.com/WSIQ838/PBX/actions/runs/49978927298) passed without real SMTP delivery. The [outbound guardrail Docker validation](https://github.com/WSIQ838/PBX/actions/runs/49979286238) passed. The [dynamic queue](https://github.com/WSIQ838/PBX/actions/runs/50097075849) and [custom hours](https://github.com/WSIQ838/PBX/actions/runs/50097701402) Docker revisions passed. The [recording Docker lab and recovery validation](https://github.com/WSIQ838/PBX/actions/runs/50100656484) passed. The [mandatory MFA](https://github.com/WSIQ838/PBX/actions/runs/50101192064) and [bulk onboarding](https://github.com/WSIQ838/PBX/actions/runs/50101977554) Docker checks passed; the [private WebRTC Docker handshake and DTLS endpoint verification](https://github.com/WSIQ838/PBX/actions/runs/50104216841) passed. The [scheduled archive Docker check](https://github.com/WSIQ838/PBX/actions/runs/50104670317) passed. [Messaging/PWA](https://github.com/WSIQ838/PBX/actions/runs/50105495455) and [aggregate queue reporting](https://github.com/WSIQ838/PBX/actions/runs/50105939586) Docker checks passed. The [queue supervisor Docker run](https://github.com/WSIQ838/PBX/actions/runs/50108071873) passed; [native voicemail management](https://github.com/WSIQ838/PBX/actions/runs/50109015618) passed; [historical CDR archive](https://github.com/WSIQ838/PBX/actions/runs/50110327176), [Windows desktop package](https://github.com/WSIQ838/PBX/actions/runs/50110844344) and [Windows preflight policy](https://github.com/WSIQ838/PBX/actions/runs/50111185701) checks passed. [Recurring closure Docker validation](https://github.com/WSIQ838/PBX/actions/runs/50111693570) and [inbound messaging Docker lab](https://github.com/WSIQ838/PBX/actions/runs/50112500498) passed; Windows apply-helper parser checks passed ([CI](https://github.com/WSIQ838/PBX/actions/runs/50113546546)); [Runtime snapshot and controlled restart Docker validation](https://github.com/WSIQ838/PBX/actions/runs/50113546653) passed; directory and agent report Docker validation are pending. Three desktop policy tests passed.
- No physical phone, softphone call, Voxtelesys, two-way audio, or production acceptance testing performed for this branch.

## 0.1.0 — Foundation (December 2026)

### Added
- Windows Docker Compose install and random administration token.
- FastAPI administration, original local console, SQLite persistence, manual Asterisk configuration generation.
- Phone extensions, a single SIP trunk, exact inbound DID and outbound test routes.
- Validation, redaction, source IP scoping, revision handling and generated snapshots.
- Initial Linux Docker smoke workflow and Windows lab documentation.

### Verification
- [Initial Linux Docker smoke check](https://github.com/WSIQ838/PBX/actions/runs/49966403601) passed.
- Owner reported both Windows Docker containers healthy and two configured extensions loaded in Asterisk.
- Phone registration, external carrier operation, emergency dialing and bidirectional media not verified.
