# PBX 0.2.0 lab-to-production acceptance checklist

This checklist separates implemented software and disposable automated evidence
from installation and live service acceptance. Do not interpret a passing source
test, loaded dialplan, healthy container or synthetic media run as proof of
production telephony. Keep 0.2.0 unreleased until the required checks and reviews
have been approved.

## 1. Release candidate review (no customer calls)

- Freeze and identify the exact source commit, container images, SBOMs, scanner
  output, Windows installer digest and build provenance.
- Verify all current CI jobs, including the isolated SIP/RTP feature matrix,
  full recovery drill, admission checks, secure deployment overlays and image
  and dependency scans, native private-bind SRTP, bounded conference calendar import,
  multi-owner messaging isolation and Windows publication fixture. Review failed earlier runs and fixes rather than
  hiding them.
- Review third-party license evidence and notices, project licensing, custom
  source security, remote access, retention, credential handling, and planned
  operational roles. Resolve approval blockers before distribution.
- Document whether optional services (TLS/WebRTC, OIDC, recording, secure
  carrier, SMS, mail, TURN, monitoring and audit export, internal messaging, dedicated personal carrier messaging) will be deployed.
  Unused optional services should remain disabled.

## 2. Disposable Windows-host lab

- Preserve the current installation and back up its volumes before any upgrade.
  Use a separate disposable Docker Compose project and nonconflicting ports for
  acceptance; do not reuse production data or real trunk credentials.
- On the intended Windows host, inspect port ownership and excluded ranges using
  the preflight tool. Resolve conflicts with any existing SIP service (including
  3CX SBC); do not stop or disable unrelated production services automatically.
- Start the lab and check container readiness, generated revision, running
  snapshot, and Asterisk uptime. Keep local-only bindings by default.
- Use the Windows install/upgrade/health scripts under an approved maintenance
  plan. Verify rollback and a fresh-host volume restore, including account MFA,
  approved directory and saved dialplan, with old issued sessions/enrollment
  links invalidated. If private internal messages were enabled, verify that restored chat memberships and retained conversations are cleared and require new opt-in. See [Windows lab](windows-lab.md), [upgrade](windows-upgrade.md)
  and [volume recovery](volume-recovery.md).

## 3. Real internal endpoint lab

- Test two authorized physical/softphone extensions, distinct SIP credentials,
  registration/removal, internal calling, bidirectional voice, DTMF, hold,
  blind/attended transfer, group/queue agent transfer, pickup, isolated parking
  lots, timeout return, conference PIN/host/waiting lifecycle and booked
  admission. Test denied routes and unreachable endpoints.
- Validate actual voicemail recording, MWI and visual voicemail controls,
  approved mail relay, IVR/prompt playback and any consented recording or queue
  supervision. Confirm negative consent and unapproved users do not record or
  supervise.
- If enabled, test trusted HTTPS/TLS/SRTP, certificate identity validation,
  WebRTC browser microphone and two-way media, restricted TURN and remote
  connectivity. The private VPN host-alias lab verified encrypted echo and plaintext refusal, not a real VPN or physical remote phone. Verify intended vendor firmware and one-time setup profiles.
  Do not bypass certificate checks. If bulk device import is used, preview approved metadata, verify conflict and stale-preview denial, explicitly apply additions and verify only intended outstanding enrollment links are revoked; test compatible firmware manually.
- If enabled, run a real OIDC provider acceptance with an approved confidential
  client and explicit immutable subject mappings; verify MFA, revocation,
  issuer restrictions and recovery access. The synthetic RS256 fixture is not
  real IdP compatibility evidence.

- If private internal messaging is enabled, verify both consenting assigned accounts, cross-user isolation, read receipts, literal-text rendering, membership reset on identity changes, opt-out deletion and retention; review host access and privacy policy. This is not carrier SMS/MMS. [Internal messaging](internal-messaging.md).

## 4. Carrier acceptance (separate operator authorization)

- Confirm the provider's SIP authentication, approved IPs, TLS if supported,
  inbound DID formatting, authorized caller ID, and spend controls in the
  provider portal. Begin with disposable credentials/test DIDs only.
- If the experimental mixed browser/carrier overlay is selected, require passing disposable mixed native echo CI at the exact release candidate first, plus a fresh matching startup report. Validate certificate SANs for both advertised names, provider TLS authentication and mandatory SDES, exact inbound DID over the dedicated TLS listener and rejection from unapproved sources or WSS, allowed/denied browser numbers in both phone modes, bidirectional audio, admission schedules, limits and cleanup. No live provider acceptance has been recorded. See [mixed encrypted deployment](webrtc-carrier.md).
- If the private mixed desk overlay is selected, require its exact-head native lab plus approved physical desk and browser calls in both directions with encrypted two-way media, concurrent registration, wrong credential/certificate/plaintext refusal, listener/firewall separation, vendor enrollment, cleanup and Windows host acceptance. See [mixed desk lab](webrtc-desk.md).
- Test inbound service routing first. Enable outbound rules only for explicitly
  approved test destinations with strict channel/daily limits and provider-side
  caps. Review CDRs and reconcile charges. No random dialing or paid test calls
  without operator approval.
- If SMS/MMS is planned, verify signed/authorized webhook ingress and a
  designated test pair; confirm content retention and provider limits.
- Emergency calling and dispatchable locations require separate provider and
  local administrator approval, jurisdiction-specific requirements and a
  coordinated authorized verification procedure. Do not use this development lab
  as an emergency calling service.

## 5. Operational release and cutover

- Obtain independent security and licensing approvals. Confirm signing,
  actual Windows installer acceptance, credential protection, DNS and firewall
  plan, certificate renewal and external monitoring/alert delivery. If metrics
  publication is used, verify the one-shot publisher under the actual task
  identity, retained prior data on failure, stale target alerts, and delivery. 
- Test backup and restore drills on the planned schedule and review CDR/media
  retention and access policy. Keep real provider credentials out of source
  control, logs, artifacts and test scripts.
- Only then approve a maintenance window, controlled migration of existing
  users/routes, real DID cutover, contingency plan and identified rollback
  owner. Never operate two active systems with the same registrations
  unintentionally.
- Publish only after the release owner approves and records the results.

The [development roadmap](roadmap.md) remains the authoritative list of
implemented and outstanding features. The checklist does not itself complete
any real-host, carrier, emergency, compliance or production approval.
