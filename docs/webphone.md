# Private browser phone (development)

The original UDP lab and optional TLS/SDES-SRTP phone lab are unchanged. By default, this **separate, internal-only** WebRTC deployment uses SIP.js 0.21.2 (MIT; bundled license at `/static/sipjs-license.txt`), WSS signaling with a trusted certificate and DTLS-SRTP media. It provides registration, calls to internal numbers/service codes, incoming answer/decline, hangup, hold/resume, mute, and RFC4733 DTMF. One registered contact per extension is supported; registering another client may replace the existing one.

## Prepare an isolated lab

Follow [certificate and private network preparation](secure-deployment.md), using a fresh project, unused port bindings, unique Docker subnet, fresh recovery token and no carrier routes. Never publish this service to the internet or change an operational PBX. The same RTP port range means two projects cannot use the same bind IP simultaneously.

Use a protected `.env.webphone` copied from the example and set:
- `PBX_EXTERNAL_HOST`: private DNS name or LAN IP matching the WSS certificate; browser must resolve/reach it.
- `PBX_WEBRTC_MEDIA_IP`: host IPv4 in a private LAN range (127.0.0.1 for same-host testing only). This host must actually own the address.
- `PBX_WEBRTC_CONTAINER_IP`: fixed address within the unique Docker subnet, default 172.29.88.10.
- `PBX_DOCKER_SUBNET`: matching unused private subnet.
- `PBX_TLS_DIR`: trusted certificate/key directory containing admin and SIP certificate pairs.
- `PBX_HTTPS_BIND_IP`: defaults to loopback; only use a private address with a restricted firewall for LAN testing.
- `PBX_HTTPS_PORT` and `PBX_WSS_PORT`: default 8445 and 8089 respectively.

Docker Desktop Windows host-to-container ICE mapping and same-port UDP publishing are not yet demonstrated with real media. This basic static ICE host candidate override requires appropriate private same-port NAT and client connectivity; the base overlay includes no STUN/TURN, remote access or SBC. A separate [private TURN relay overlay](turn-relay.md) supports an independently operated restricted TLS/TCP relay; the [disposable Linux browser and restricted TURN relay job](https://github.com/WSIQ838/PBX/actions/runs/50442084691) passed direct and relay-only encrypted audio and native teardown. Actual Windows/off-LAN deployment remains unverified.

Start only the administrator first:

```powershell
docker compose --env-file .env.webphone -p pbx-webphone -f compose.yaml -f compose.webrtc.yaml up -d --build --wait admin
```

Open the HTTPS admin address matching the trusted certificate. Create two extensions and named extension accounts. Record their separate SIP credentials securely. Generate the snapshot, then use the same overlay to start the Asterisk engine:

```powershell
docker compose --env-file .env.webphone -p pbx-webphone -f compose.yaml -f compose.webrtc.yaml up -d --build --wait
```

Sign in as an assigned extension user, open **Web phone**, enter the SIP password and select Connect. Passwords are not returned by the profile endpoint or stored by the browser app. A registered status requires a registration callback; generating a snapshot isn't proof that the engine loaded it. Browser media is not captured until a call requires it. Keep the signed-in browser workspace open while connected. You can navigate between workspace pages without disconnecting the single foreground phone. A compact call dock provides the available call controls outside the phone view. Subsequent draft edits require regeneration and engine restart. Register-only accounts, portal and SIP passwords are separate credentials; revoking portal access alone does not revoke SIP credentials. Rotate the extension SIP password and apply the configuration when retiring a phone.

## Deferred acceptance

Check trusted HTTPS and WSS certificate validation, register two browsers using distinct extensions, test incoming and outgoing internal calls, verify two-way audio/DTLS-SRTP, busy, hold/resume, mute, DTMF and disconnect/reconnect. Confirm the firewall blocks untrusted networks and no external routes or emergency dialling exist. Browser page close, background suspension and network loss may interrupt calls. This is not a native mobile client and does not provide background ringing, PUSH or remote NAT traversal. Do not use for emergency service.

CI covers source/API tests, bundling, disposable HTTPS/WSS handshake and endpoint option checks. A handshake is not evidence of successful SIP or media calls.

References: [Asterisk WebRTC configuration](https://docs.asterisk.org/Configuration/WebRTC/Configuring-Asterisk-for-WebRTC-Clients/), [SIP.js SimpleUser](https://sipjs.com/guides/simple-user/).

## Installable desktop and mobile web app

The HTTPS console includes a web app manifest, locally generated icons and a minimal service worker. Supported browsers can install it using their **Install app** or **Add to Home Screen** menu. This is the same responsive web interface in a standalone window on Windows/macOS/Linux or a supported Android/iOS browser. All sessions, user data and media remain network-only; the service worker never writes them to a cache and an offline navigation only displays a reconnect message.

The installed app still requires a private HTTPS connection and foreground browser calling. It is not a native executable, Android/iOS package, remote SBC or push/background phone. Each operating system and browser installation path and live calls require acceptance testing.

## Headless browser media acceptance

The disposable GitHub Actions browser lab adds an actual foreground portal sign-in, WSS digest registration and internal *43 echo in a fresh headless Chrome/Chromium profile. It uses only generated synthetic credentials, an artificial microphone, fixture certificate public-key pins and the private loopback lab. Rather than treating a successful signaling handshake as media, it checks the real peer connection DTLS transport and advancing inbound/outbound RTP and inbound audio-energy counters. It then hangs up and deregisters. The fixture refuses non-CI execution and removes its synthetic credential/profile. The first run signed in, registered over WSS and reached the connected echo dialog, but media was not verified. The [corrected private ICE mapping run](https://github.com/WSIQ838/PBX/actions/runs/50439343679) verified connected DTLS, 101 returned and 101 sent synthetic audio packets, and rising inbound audio energy. Its deregistration step timed out. The [follow-up WebRTC job](https://github.com/WSIQ838/PBX/actions/runs/50439821004) passed using 100 packets in each direction, increasing received audio energy and independently observed native channel and contact removal after hangup/deregistration. The follow-up fixture checks native Asterisk channel and contact removal separately, logs only sanitized SIP transaction metadata on failure and allows bounded protocol teardown. The browser controller warns if shutdown is not confirmed and prevents reconnecting while it is uncertain. The [restricted TLS coturn browser job](https://github.com/WSIQ838/PBX/actions/runs/50442084691) also passed relay-only ICE selection, 100 received / 101 sent synthetic audio packets over DTLS-SRTP, observed UI relay status and native teardown. Actual off-LAN/Windows connectivity, mobile permissions and background operation remain separate validation.

## In-call media diagnostics

The SIP call status and media status are separate. During a call the media
line reports whether an encrypted DTLS transport has been observed, whether
the selected local ICE candidate is a TURN relay or a direct path, and whether
audio RTP packet counters increased in each direction during the latest
sampling interval. A connected SIP dialog does not prove audio works, and
packet counts do not prove that a person can hear the call. Silence, hold,
or renegotiation may temporarily stop packet counters. Failed/interrupted
connections and unavailable statistics are distinguished from working media;
when the profile requires a relay, an unconfirmed relay path is explicitly
reported. A peer-reflexive ICE candidate is not assumed direct or relayed;
TURN is confirmed only when the browser reports explicit TURN transport
metadata for the selected candidate or its exact address, port and protocol
match a locally observed relay candidate. Those observations stay local. The browser reads statistics locally, does not upload or persist
them, and removes listeners and polling when the call ends or the page closes.

The assigned user's internal directory can open a different extension in the web phone when the current draft is generated for the WSS deployment. This only fills in an eligible internal number after the profile loads; the user must still connect and press Call. Directory selection does not initiate calls or authorize external or emergency dialing.


## Optional mixed encrypted carrier lab

The separate [mixed WebRTC/carrier deployment](webrtc-carrier.md) enables the browser's assigned exact outside dial forms over a secure TLS/SDES-SRTP trunk without exposing plaintext SIP. It is **experimental**, separate from the default internal-only setup. In the mixed profile, an approved-number selector prepares a number but never initiates a call. Only an explicit Call action places it. Schedules, per-extension admission, trunk limits and exact provider destinations remain enforced by the PBX. No emergency calling is enabled.

## Microphone selection

Before connecting, use **List microphones** to explicitly request microphone permission, enumerate available audio inputs and select a named headset or the system default. The temporary permission-test stream is stopped after discovery, including if the permission dialog resolves after leaving the page. Selection is locked while registered. If the selected headset disappears, disconnect and list microphones again or select the system default. The browser uses an exact selected-device constraint; it does not silently switch a failed selection to another microphone. Identifiers and labels stay in page memory only. The selected device remains fixed while registered and resets when reopening a disconnected phone or closing the signed-in workspace. No camera is requested. Actual device compatibility remains a physical/client acceptance item.


## Incoming calls in the foreground

The **Ring on incoming calls** option uses a locally synthesized tone, with the audio context initialized by clicking Connect or enabling the ringtone. It stops on answer, decline, disconnect or closing the browser workspace. Browser autoplay policy, the operating system audio route and volume can prevent audible ringing; the incoming call buttons and status remain visible. No notification, background ringing, microphone or audio upload is triggered by the tone. Keep the signed-in foreground workspace open to receive calls.

[Native foreground incoming and exact microphone tests passed](https://github.com/WSIQ838/PBX/actions/runs/50538658608): decline, answer, local tone lifecycle, actual encrypted synthetic RTP and cleanup. Physical microphone, speaker, actual device ringtone audibility and background behavior remain unverified.


## Current call details

The phone shows the dialed target or the caller ID supplied by the native incoming SIP session. A bounded display name and numeric identity are shown when available; unknown caller details remain unknown. This indication is not authentication and never grants a call permission. A monotonic connected timer starts only after the answer callback, includes hold time and is not a billing or CDR record. Caller details and timer clear at termination and are not persisted or uploaded.

The direct native browser acceptance now also checks actual sender track mute/unmute, SIP re-INVITE hold/resume and restored encrypted audio, and browser RFC4733 entry into a test IVR/conference PIN. [Native direct and relay acceptance passed](https://github.com/WSIQ838/PBX/actions/runs/50539991731), including 135 received/sent incoming packets, actual browser mute/unmute, hold/resume and conference PIN, and 100 packets each direction over the independently verified relay-only path. Physical endpoint controls remain separate.


A later [native run](https://github.com/WSIQ838/PBX/actions/runs/50680465224)
passed incoming internal chat UI, outgoing encrypted media, mute/hold and
conference DTMF, then timed out during the native WSS contact qualification
before inbound origination. The browser now sets its SIP Contact user to the
authenticated extension via the public user-agent option, with bounded
repeat native OPTIONS qualification checks and fixed-category sanitized
signaling diagnostics. The native gate still requires a qualified contact
and both inbound calls with encrypted audio and teardown. Fresh CI pending.


The [next run](https://github.com/WSIQ838/PBX/actions/runs/50681025362)
confirmed SIP parser rejection during native OPTIONS, after successful chat
and outgoing-call checks. A new local SIP.js grammar regression demonstrates
that a digit-leading single-label Docker hostname is invalid in a SIP From
URI, while an explicit advertised host and stable hostname parse correctly.
The Asterisk container now uses a stable hostname and browser endpoint
configuration explicitly uses the advertised From domain. The native
qualification assertion also requires an observed browser 200 OPTIONS
response rather than relying on a previously available contact. Safe fixed
header-category diagnostics assist further investigation without raw SIP
content. [The corrected full native direct/relay browser job passed](https://github.com/WSIQ838/PBX/actions/runs/50681563020): actual OPTIONS responses and qualified inbound origination, incoming 135/135 RTP, outgoing 100/100 RTP, controls and relay-only 101/101 RTP with 104 independently counted relay packets and direct UDP denied, and native teardown. Real remote networks, Windows and physical endpoint acceptance remain open.


## Current phone session calls

The foreground browser phone includes a local list of the 30 most recent
completed/failed calls it observed, with direction, remote display label or
dialed target, local end time, connected duration, and a conservative result.
This is not the server CDR, a verified missed-call list for other phones, or a
billing record. No entries, passwords, SIP headers, keypad digits or audio are
sent to the server or saved in browser storage. Select **Clear history** to
remove all entries; the list is also cleared on disconnect, loss of
registration, reopening a disconnected phone and browser page exit. In-app navigation while registered retains the existing in-memory history.

Only a previously dialed allowed numeric internal destination can be prepared
from history. Feature codes and incoming caller IDs are never replayed. The
button only fills the number field: the user must explicitly select Call to
initiate a new SIP dialog. The normal current profile and server dialplan still
apply. No public/external or emergency calling is added.

### Permission and lifetime

The foreground phone periodically requests a read-only assigned-user lease, also checked on workspace navigation, foreground return, and before placing or answering a call. This check does not return SIP or TURN credentials and does not renew the portal session. Failure, timeout, a changed assignment/network, or a changed generated revision closes the local phone. This is best-effort browser lifecycle enforcement: timer throttling can delay checks, and it cannot revoke separate SIP credentials. Sign out or explicitly disconnect when finished; rotate SIP extension credentials and apply configuration to retire an independent endpoint. No background mobile/push capability or carrier/emergency dialing is enabled by the workspace change.

### Transfer, parking and group pickup controls

The browser phone exposes **Call features** only when the assigned extension's
current generated policy contains applicable capabilities. Asterisk's running
endpoint and the actual bridge remain authoritative; the profile and non-renewing
phone lease contain the same saved capability list. Nothing here changes route
admission or applies a snapshot.

- **Blind transfer (native SIP REFER):** available only in the existing isolated
  direct-call-only lab and only for an explicitly enabled extension. Choose an
  exact different configured phone number during an active unheld call. The UI
  distinguishes submission, acceptance, progress, reported destination answer,
  refusal and unknown outcome. It never treats a 2xx REFER receipt as an answered
  call, and allows at most one attempt in a dialog. Do not disconnect the original
  call to force transfer completion. There is no native attended REFER or multiple
  simultaneous browser dialogs.
- **Start blind / attended transfer:** for an extension configured for DTMF
  transfer, the quick actions queue only fixed RTP DTMF feature codes `#1` or
  `*2` for an eligible direct outgoing phone target. Listen for the engine prompt
  and enter the destination manually on the in-call keypad. The browser does
  not interpret a DTMF send, consultation or bridge as a successful transfer.
  Handset-style manual feature-code operation is still subject to the actual
  bridge's permissions. Service and forwarded calls cannot use quick actions.
- **Request park:** for an eligible direct outgoing call within the assigned
  parking lot, queue only `#72`. Listen for the announced space; no occupancy or
  success is inferred from SIP status or local tone queueing. Manual `#72` remains
  subject to the actual bridge. **Prepare retrieval** fills one of the ten
  assigned numeric slots, but does not dial or access another lot. Select Call
  explicitly; the engine checks membership and whether a call is present.
- **Prepare group pickup:** fills `*8` only for an assigned pickup group. Explicit
  Call is required, and only the native engine may authorize pickup.

Quick feature codes exclude targets configured for forwarding, DND or voicemail
and are not offered during incoming/service, held or busy dialogs. Even direct
outgoing bridges may behave differently at runtime, so the user must explicitly
confirm tone sending and listen for the result. A feature workflow does not
automatically originate a second call, disclose a raw SIP URI or use a carrier
route. Source tests exercise authorization, per-dialog duplicate suppression,
stale and uncertain callbacks, fixed tone sequencing, and prepare-only
behavior. The disposable browser echo fixture exercises assigned parking/pickup
preparation and disabled feature actions on an echo dialog; actual browser
REFER, attended feature transfer and parking media acceptance remain separate
native scenarios to validate.

## Optional saved browser call history

The Phone view has two independent histories. The current browser session list
is volatile and cleared on disconnect; saved call history is **off by default**.
An assigned extension account may explicitly enable saving future observations,
refresh its own entries, clear them while retaining consent, or disable and
clear. After manual phone disconnect, saved entries remain available to the
signed-in account. Signing out clears the browser view, not the stored entries.
An administrator changing the account's role/extension, disabling it, resetting
credentials, changing MFA enrollment or changing its OIDC binding also removes
saved entries and revokes consent. The separate account endpoint never
aggregates physical phones, carrier CDRs, billing or recordings.

Only completed observations under consent captured at the beginning of the
dialog are eligible. A disconnected or lost browser dialog is not fabricated
into a finished call. A server receipt time, direction, bounded numeric
reported peer, observed result and browser-measured connected seconds are stored
(up to 100 entries, 30 days). Caller names, raw signaling, recordings, passwords,
PIN/keypad digits and star feature codes are not saved. Numeric internal
destinations can be prepared, never automatically called; incoming identities
are not verified caller IDs and cannot be redialed from this list. An
observation is client-reported, not authoritative evidence of a call, answer,
duration, route or charge. No emergency or external outbound dialing is added.

The HTTPS history endpoint uses the assigned session without extending idle
expiry. Writes require current generated WSS configuration; save consent and
session identity are checked again within the store transaction. Clear/disable
rotate or remove consent, so delayed writes cannot restore deleted entries.
Expired entries are filtered on read and pruned hourly while the service is
running. Timeout or failed save displays an uncertainty status; no offline
queue or local browser storage is used. Database and full-volume encrypted
backup archives may still contain private metadata; erasure from historical
backups, PostgreSQL WAL, disk snapshots or underlying storage is not promised.
Full-volume restore and logical recovery remove prior journal consent and
observations; portable configuration backups omit them. Reviewed SQLite-to-PG
staging refuses active journal consent. SQLite adds the field automatically.
Fresh owner-provisioned PostgreSQL lab schema v6 includes it; existing v6
installations without the optional column continue with the feature unavailable.
No production database migration or carrier validation is implied.

## Receptionist switchboard

In the assigned HTTPS employee workspace, Switchboard shows the same
consented directory and favorites as People, with name/extension and
phone-status filters. Prepare call opens the existing phone with the numeric
internal destination filled, but does not connect or dial. When registered
and idle, assigned parking slots and pickup can be prepared. A permitted
active direct call can review transfer or park controls; native REFER
selection is bound to the current dialog and still requires confirmation.
No slot occupancy, other user's call details, or new SIP permissions are
exposed. The connected phone remains in the foreground workspace dock.

## Optional two-line calling

Before connecting, select **Enable two-line calling for this connection**.
The browser uses a single SIP registration with at most two local dialog slots.
A second incoming call appears on the other line. Confirm Hold on the active
line, select the waiting line, then Answer; to return, hold the current line,
select the first line, then Resume. You can also select an empty line after
holding the current call and explicitly dial an allowed internal destination (or an assigned exact carrier number in the experimental mixed deployment).
The persistent call dock also displays both lines while you navigate the workspace;
its line selectors use the same hold-before-switch rules. Ending a call never
automatically resumes another. The selected established
dialog alone gets the microphone and playback; unconfirmed signaling or unsafe
media state disconnects instead of permitting overlapping audio. A third
incoming dialog is rejected; a late callback cannot select a reused slot.
Each completed dialog has its own session history observation, subject to
existing optional saved-history consent.

Single-line mode remains the default. Two-line mode currently excludes guided
transfer, parking/pickup shortcuts, inbound REFER, and conferencing between
the two dialogs. Internal-only mode continues to refuse external numbers; mixed mode uses the same exact per-user carrier permission as single-line mode. Connection
loss or permission revocation ends both lines. Browser/device, relay-only multi-dialog acceptance, and live carrier
interoperability require verified results (the isolated CI exercises both
direct waiting and relay-only outgoing calls, plus a separate experimental mixed echo fixture); no real external, paid or emergency calls are performed by automated tests.
