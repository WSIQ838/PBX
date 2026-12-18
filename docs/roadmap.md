# Development roadmap

Status of v0.1.0 is **local source tests and Linux Docker smoke test passed; the owner reported both Windows containers healthy and two extensions loaded; live calls not verified**. [CI evidence](https://github.com/WSIQ838/PBX/actions/runs/49966403601).

## Milestone 1 — Foundation
- [x] Docker/Windows-oriented repository layout, Compose and PowerShell bootstrap.
- [x] Local admin API and original console.
- [x] Validated extension, single-trunk and basic route data model.
- [x] Asterisk configuration rendering, explicit snapshot generation and manual apply.
- [x] Local source tests and safety-oriented lab procedure.
- [x] Build and start both images, generate a snapshot, and verify the test endpoint and dialplan on a disposable Linux Docker CI runner.
- [x] Original 0.1.0 Windows startup and endpoint loading reported by owner.
- [ ] Install and validate the 0.2.0 upgrade on Windows.
- [x] Isolated synthetic SIP digest-registration and PCMU echo protocol fixture with no carrier trunks.
- [x] Isolated SIP/RTP lab passed digest registration, internal call and 60 matching PCMU echo payloads, followed by deregistration ([CI](https://github.com/WSIQ838/PBX/actions/runs/50163879214)).
- [x] Extended synthetic two-extension direct-call lab passed: 100 matching PCMU RTP payloads each direction, both registrations removed ([CI](https://github.com/WSIQ838/PBX/actions/runs/50199121102)).
- [x] Expanded disposable SIP lab passed ring-group synthetic two-way RTP, opt-in native MixMonitor audio/finalization and verified internal administrator disconnect ([CI](https://github.com/WSIQ838/PBX/actions/runs/50222430420)).
- [ ] Validate physical SIP clients, provider authentication, external calls and real two-way media.

## Milestone 2 — Core PBX
v0.2.0 implementation (all seven current workflows passed at revision `ed794a6a24`; subsequent changes and live calls still require acceptance):
- [x] Ring groups (parallel or sequential), static queues, PIN-protected conference bridges, voicemail, DTMF menus and weekly same-day time conditions: validated model, real Asterisk rendering and console.
- [x] Inbound DID routing to service numbers, including schedule → menu → queue/group/extension.
- [x] Read-only authenticated recent CDR view (CSV, up to 200 records).
- [ ] Runtime tests for every service; browser microphone capture/preview acceptance, other automatic/future regional holiday policies, live SMTP relay and native web voicemail acceptance, richer queue reporting and supervision and actual transfer/parking tests remain open.
- [x] Multiple SIP trunks with non-overlapping IP identification, exact per-trunk inbound routes and opt-in unavailable-channel failover.
- [x] Voxtelesys-specific account setup guidance and optional local per-trunk outbound channel capacity limits, independent primary/failover admission. The disposable [native Asterisk admission lab](https://github.com/WSIQ838/PBX/actions/runs/50223060355) passed independent trunk-group limits and capacity release at revision `afb552a840`; no provider calls.
- [x] Additional Twilio Elastic SIP Trunking and Telnyx account-guidance selectors, INVITE digest authentication without REGISTER and explicit provider destination validation.
- [x] Separate explicit TLS/SRTP carrier lab overlay, trusted CA bundle, SIPS URI and mandatory SDES-SRTP trunk, uniform deployment security and startup snapshot opt-in matching.
- [ ] Live additional-carrier and failover interoperability, secure trunk acceptance and provider-side spend controls.
- [x] Exact per-extension outbound permission status, weekly timezone-aware schedules and bounded call duration; no wildcard dialing.
- [x] Mandatory local exact-route admission guardrails: configurable global/per-extension concurrent channels, per-extension persisted daily admission and minimum gap, single engine.
- [x] Optional exact NANP dial-form aliases sharing the same outbound permission and admission checks; overlapping routes rejected.
- [x] Separately opted-in exact non-NANP international-format test routes, scheduled-only with identical dial/provider number, 300-second maximum duration, required daily reservation and primary/failover channel caps; no live international calling.
- [x] Optional persisted single-engine global UTC-day maximum-duration reservation circuit breaker (not a provider spend cap).
- [ ] Broader production number normalization, international provider interoperability, broader permission policies, provider-side emergency routing, carrier spend controls and multi-engine toll-fraud monitoring.
- [ ] Emergency calling requirements and verified dispatchable location/provider integration.
- [x] Extension DND, configurable ring duration, cycle-checked internal forwarding and exclusion of DND group/queue members.
- [x] Opt-in DTMF internal-only transfers for direct calls and echo test feature code.
- [x] Optional answering-member ring-group and queue DTMF transfer to a dedicated phone-only context, all members explicitly permitted, no pickup groups, no caller transfer/redirect/parking/trunk authority; actual transfer acceptance pending.
- [x] Overnight weekly schedule windows and explicit calendar-date holiday closure overrides.
- [x] Optional standard US federal observed-date calendar (including weekend substitutions/year boundary); no automatic special/state holidays.
- [x] Offline region-specific GOV.UK holiday JSON import (England/Wales, Scotland, Northern Ireland) and any-region date CSV preview/explicit merge, with finite date window, duplicate merge and no automatic schedule changes.
- [x] Custom daily/split weekly shifts, fixed annual month-day closures and configured recurring weekday-of-month closures, including leap-year handling.
- [x] Queue priority, capacity, wrap-up, opt-in own-agent pause/resume codes, personal portal listing and bounded queue telemetry.
- [x] Opt-in dynamic queue login/logout for assigned agents, nonpersistent runtime membership and fallback routing.
- [x] Internal parking, member-only spaces and bounded timeout; group-scoped ringing call pickup.
- [x] Additional eight isolated static internal parking lots with disjoint ranges, exclusive phone membership, lot-specific timeout destination and cross-lot pickup rejection; native DTMF/retrieval acceptance pending.
- [ ] Remaining advanced service behavior: other automatic/future regional holiday policies, native SIP transfer, actual group/queue transfer acceptance, external-call parking and native multi-lot call acceptance.
- [x] Authenticated IVR greeting WAV upload, browser capture/encoding, preview, reference-checked removal and generated assets.
- [x] Local text-to-speech greeting preview with explicit upload, basic English (US/UK) and Spanish synthetic voices, bounded PCM conversion and no script in audit.
- [ ] Browser microphone compatibility, synthetic voice pronunciation and live IVR playback verification.
- [x] Recent CDR source/destination/date/disposition filtering, record counts and audited CSV export for administrators/operators.
- [x] Opt-in explicitly dialed internal recordings with notice, scoped approved endpoints, fixed archive quota, age retention and audited admin playback.
- [x] Optional persisted bounded CDR archive with cursor/checkpoint, retention, daily UTC summary, filter pagination and audited export.
- [x] Offline conservative normalized PBX/carrier CDR comparison with mutual unique candidate matching, exact USD charge aggregation and discrepancy report; no provider integration.
- [x] Explicit caller-consented opt-in queue recording, separate agent notice and approved agents, no service transfer, bounded total duration, private queue recording identifiers and existing retention/export/deletion workflow.
- [ ] Full carrier reconciliation and original log retention, production consent/policy review, direct external recording and actual queue/recorded-call verification.
- [x] Audited completed-recording WAV export and opt-in individual deletion, applied-policy and digest checks, verified removal receipts, and invalidated recovery control state.
- [x] Periodic read-only engine status via dedicated telemetry volume (no Docker socket or AMI/ARI exposed).
- [x] Bounded aggregate queue event reporting for administrators/operators (counts, wait/talk averages, staleness; no caller IDs).
- [x] Fixed 30/60-second connected wait threshold counts and measured-sample percentages in recent and opt-in daily queue/agent analytics, with old checkpoint partial-coverage handling; not reconciled SLA.
- [x] Scoped opt-in administrator queue membership supervisor (pause/resume, dynamic login/logout, verified state, stale/boot checks).
- [x] Opt-in per-agent event aggregates for assigned agents, operations/admin only, bounded sample with no caller identifiers.
- [x] Opt-in persistent aggregate queue/agent history with 30-day UTC retention, atomic checkpoint, draft scope, date/queue filters and discontinuity indication.
- [x] Audited bounded daily queue/agent aggregate CSV export with explicit data freshness, discontinuity and unknown-value semantics; current-policy scope.
- [x] Explicit consent-only queue supervisor listen/whisper/barge exact feature-code rendering, separate uploaded disclosure, scoped agent-leg tag and supervisor portal code list.
- [ ] Native/physical supervisor media acceptance, complete reconciled contact-center reporting, broader AMI/ARI live event and active-call controls.
- [x] Optimistic one-step previous draft restoration; save/generate/restore activity history.
- [x] Encrypted portable configuration/account/greeting backup and revision-checked draft restoration, with session revocation.
- [x] Offline full-volume encrypted archive and fresh-project recovery helper with session/enrollment revocation.
- [x] Schedulable noninteractive stopped-volume archive helper for reviewed clean Windows checkout, protected passphrase mount, full authentication/readback before exclusive publication, optional verified owned-archive retention and no automatic service stop/start.
- [x] Optional automatic encrypted configuration/account/greeting archives with interval, retention and recovery administrator status.
- [x] Private runtime snapshot staging, exact startup identity status and operator-run Windows apply helper with active-call refusal and explicit restart confirmation.
- [x] Offline signed Ed25519 audit checkpoint and independent overlap comparison with protected operator-held signing key and read-only state mount.
- [ ] Real Windows apply/rollback drills, live service checks, real scheduled full-volume disaster recovery operation and fresh-host restoration, continuously off-host anchored/append-only audit and independent centralized monitoring.
- [ ] PostgreSQL migration and schema migrations when appropriate.

## Milestone 3 — Endpoint administration
- [x] Manual generic SIP setup profiles and administrator-only credential rotation with limited disclosure.
- [x] One-time HTTPS-only generic JSON and initial Yealink V73 configuration enrollment (revision binding, token digest, expiry/revocation).
- [x] Initial Grandstream GXP21xx account-1 HTTPS XML enrollment lab template, strict MAC filename and mandatory TLS/SRTP.
- [ ] Device firmware compatibility, additional vendor/model templates, discovery and scheduled reprovisioning.
- [x] Separate internal-only TLS SIP and mandatory SDES-SRTP mode; certificate-based TLS handshake CI.
- [ ] Validate encrypted SIP/media with real phones and secure carrier TLS/SRTP interoperability.
- [ ] Remote endpoints/SBC with robust NAT traversal.
- [x] Named local accounts, three scoped roles, department metadata, actor-attributed activity, expiring/revocable sessions, optional TOTP MFA and local recovery reset.
- [x] Optional host-enforced named-account MFA policy (privileged roles or all accounts); limit pre-enrollment sessions to identity, setup and logout.
- [ ] Centralized identity providers, tenant boundaries, continuously immutable/off-host audit and formal security review.
- [x] Optional HTTPS administration with operator-supplied certificate/key and default loopback binding.
- [ ] Production remote administration hardening/certificate renewal and VPN/firewall acceptance.

## Milestone 4 — User communications
- [x] Personal extension portal for own draft DND, ring duration, forwarding and searchable directory, per-account internal favorites and opt-in coarse phone presence.
- [x] Private browser softphone source with WSS, DTLS-SRTP, internal dial and incoming controls, DTMF and scoped profile.
- [ ] Browser registration and real media acceptance, mobile/background behavior, TURN and remote connectivity.
- [x] Installable standalone HTTPS web application shell for supported desktop/mobile browsers (foreground only, no private caching).
- [x] Windows foreground desktop web-phone shell, HTTPS origin restrictions, ephemeral session, microphone-only policy, unsigned installer workflow.
- [ ] Verify installation and runtime on target platforms; independent native SIP/mobile and push/background ringing.
- [x] Opt-in assigned-user visual voicemail preview and playback through a bounded read-only dedicated mirror.
- [x] Separately opted-in own-mailbox native read/unread/delete for supported message IDs; verified engine response and scoped receipt.
- [x] Optional mailbox email notifications with certificate-verified SMTP TLS and optional bounded WAV attachments.
- [x] Voxtelesys outbound SMS/MMS preview and restricted API test adapter with persisted attempt controls and status lookup.
- [x] Independent opt-in Voxtelesys inbound MO lab receiver with bounded authenticated notifications, test allowlists and audited administrator inbox.
- [x] Named assigned-user private external address book with bounds, search, version-checked edits and deletion, no carrier authorization.
- [x] Organization-wide shared business directory with administrator-only editing, read-only assigned users, version checks, audit metadata and encrypted portable recovery.
- [ ] Live SMTP relay interoperability, richer presence, external CRM integration, real voicemail-management acceptance, verified live SMS/MMS and public webhook security, attachments and conversation history.
- [x] Conference participant-only keypad controls, optional join-muted and per-participant duration limits.
- [x] Opt-in live conference moderation dashboard with room-level participant count and administrator lock/unlock, native verification, operator read-only status and scoped private startup policy.
- [x] Direct-dial members-only conference ACL plus mandatory PIN; denies shared contexts, DIDs, IVRs, schedules and transfers.
- [x] Optional members-only hosted meetings with separate redacted host PIN, marked host profile and attendee wait/end-marked lifecycle; optional timezone-aware weekly direct-admission windows.
- [x] Opt-in two-party direct internal-call observation and administrator disconnect with scoped verified engine receipts; operator read-only access.
- [x] One-off members-only room admission booking windows, non-overlap and DST-safe exact UTC gates, exclusive end boundary, host/attendee scope.
- [x] Assigned-user upcoming private conference bookings list and tentative private iCalendar export, per-installation event identity and no PINs.
- [x] Optional cross-room exclusive one-off booking validation for shared members using half-open UTC intervals, and privacy-scoped overlap warnings in the personal portal and calendar export.
- [ ] Real hosted conference PIN/media/waiting lifecycle and booking-boundary acceptance, external calendar invitations and weekly/external-calendar clash or actual meeting-overrun handling, participant-specific controls and broader active-call control UX.

## Milestone 5 — Release engineering
- [x] Linux CI image builds, service configuration and disposable recovery drill.
- [x] CI workflow for Python and npm dependency advisories, fail on audit errors or qualifying findings; JSON reports and release-security review checklist.
- [x] Image/OS and library advisory CI with checksum-pinned scanner, exact image IDs, build-specific CycloneDX SBOM and strict high/critical and evidence gate.
- [x] Reviewed initial image findings and remediated them without scan exclusions; both final runtime image scans passed with zero reported rows ([CI](https://github.com/WSIQ838/PBX/actions/runs/50198169186); [repeat scan](https://github.com/WSIQ838/PBX/actions/runs/50199121089)).
- [ ] Exact release image rescan, custom source security review, packaged runtime/installer toolchain review and additional isolated integration tests beyond the verified internal echo, direct call, ring group, recording and admission fixtures.
- [x] Windows base-stack host port preflight with listener/PID, reserved port and local IPv4 diagnostics, including recognition of already-published project mappings.
- [x] Windows preflight source/policy CI and earlier desktop package build.
- [x] Direct NSIS Windows lab installer source, replacing vulnerable legacy packaging dependency tree; explicit file ownership and disposable installation/uninstallation CI.
- [x] Replacement npm packaging audit and Python/browser advisory checks passed.
- [x] Direct installer CI build, checksum and disposable Windows install/uninstall verification.
- [x] Explicit operator signing helper with reviewed digest, trusted Windows SDK and chosen certificate, timestamp and verification; no production credentials in CI.
- [ ] Actual production signing and signed installer acceptance, target Windows runtime and browser/media verification.
- [x] Read-only Windows JSON health probe for core/optional container readiness, deployment revision and channel count monitoring.
- [x] Offline sanitized Prometheus textfile adapter for independent monitoring, bounded metrics, freshness and atomic publication.
- [x] Controlled Windows base-service upgrade helper with exact commit, clean checkout, acknowledged backup and maintenance, preflight/idle recheck, no automatic source or draft mutation.
- [ ] Windows preflight, health-probe and upgrade-helper real host acceptance, backup and restore, external collector setup/alert delivery and escalation.
- [x] Generic new-extension CSV import with read-only preview, atomic revision-checked draft, one-response random credentials and previous-draft rollback.
- [x] Offline explicit-header CSV conversion of approved extension inventories (3CX/FreePBX/other exports), with validation and no discarded credential output.
- [x] 3CX/FreePBX migration and rollback runbook (inventory, isolated target, release gates and controlled cutover).
- [ ] Source-version-specific field mappings, approved device/carrier migration and live rollback rehearsal.
- [ ] License and third-party obligations review.
- [ ] Production validation, documentation, packaging and version 1.0 release.
