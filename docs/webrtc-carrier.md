# Mixed encrypted browser and carrier calling (experimental)

This is a separately selected development profile, not an instruction to expose
the PBX on the Internet or to replace a live phone system. The default
[private WebRTC deployment](webphone.md) remains internal-only. The separate
[secure physical-phone deployment](secure-deployment.md) remains TLS/SDES-SRTP.

## Isolation and explicit configuration

- Use a new disposable Compose project and fresh volumes. Compose v2.24.4+
  supports the port override. Apply the three files in the documented order.
  Do not combine them with the secure-only physical-phone, UDP, or remote-phone overlay. The separate experimental [mixed desk overlay](webrtc-desk.md) may be applied last.
- Configure the private browser HTTPS/WSS deployment as in the WebRTC guide.
  Supply trusted admin and SIP certificates/keys in the configured TLS directory.
  The SIP certificate must match the browser's `PBX_EXTERNAL_HOST` **and** the
  separate advertised `PBX_CARRIER_EXTERNAL_HOST`; use both certificate SANs
  where these differ. Install only the approved carrier trust chain as
  `carrier-ca.pem` beside the SIP certificate. Do not bypass validation.
- Set `PBX_CARRIER_EXTERNAL_HOST` explicitly to the independently verified
  carrier-facing signaling/media address. TLS signaling uses TCP 5061, while
  WSS uses its separate configured port (default 8089). The carrier TCP bind
  `PBX_CARRIER_BIND_IP` defaults to loopback. Keep the browser and administration
  binds private; a provider-facing NAT/firewall requires an independently
  approved design and source restrictions. For external media, UDP
  10000–10200 must reach the private WebRTC media bind address. Verify
  advertised addresses, NAT, forwarding, certificate identity and two-way
  media in the intended network before enabling any live carrier.
- The overlay has no UDP SIP listener or plaintext SIP/RTP fallback.
  Browser endpoints require DTLS-SRTP; trunks require SDES-SRTP. Outbound TLS
  requires carrier certificate verification; inbound carrier IP identification
  is limited to configured public IPv4 /24-or-narrower sources. The generated
  inbound dialplan additionally checks encrypted signaling and the dedicated
  local TLS listener before routing exact DIDs. Native positive inbound and
  wrong-listener acceptance are included in the disposable validation workflow; IP identification is not
  mutual TLS authentication.

Use the same three Compose files throughout the lab, including generation,
restart and cleanup. Example (PowerShell, disposable environment file populated
with the private host addresses and certificates described above):

```powershell
docker compose --env-file .env.mixed -p pbx-mixed -f compose.yaml -f compose.webrtc.yaml -f compose.webrtc-carrier.yaml config --quiet
docker compose --env-file .env.mixed -p pbx-mixed -f compose.yaml -f compose.webrtc.yaml -f compose.webrtc-carrier.yaml up -d --build --wait admin
```

Sign in using a local recovery/admin account. Create assigned test extensions,
configure only authorized synthetic secure trunk fixtures, and save exact
inbound/outbound rules. Generate the current snapshot. Then start the engine:

```powershell
docker compose --env-file .env.mixed -p pbx-mixed -f compose.yaml -f compose.webrtc.yaml -f compose.webrtc-carrier.yaml up -d --build --wait
```

Changing the deployment host requires regenerating the configuration and
restarting the engine. The engine refuses a snapshot without the matching
mode, opt-in and carrier host. The read-only deployment diagnostic includes
the same network identity as the admin. The mixed browser profile and lease require a fresh engine report matching the exact generated snapshot directory, network and revision; stale or not-yet-applied carrier policies refuse browser connection and revoke the foreground lease. Confirm both TLS and WSS transports
are loaded and no UDP SIP transport is present.

## Assigned user experience

When the assigned user's current generated configuration has an enabled
exact outbound route, the dialer lists the permitted number (and explicitly
enabled aliases). Selecting **Prepare number** only fills the input: the user
must press Call. In both single-line and optional two-line mode, unapproved
outside numbers are rejected before a SIP INVITE; Asterisk still enforces
its independent exact routes, schedules, connection limits, daily admission
budgets and destination mappings. Disabled routes and internationally disabled
routes are not listed. No unrestricted dial patterns, external transfers,
emergency routing or arbitrary SIP addresses are introduced.

The foreground call details may display the dialed number. The optional
browser observation journal continues to redact outgoing external number
strings (and feature codes); it is not an authoritative carrier billing
record. The existing directory and transfer shortcuts remain internal.

## Evidence and release gates

The dedicated CI workflow `mixed-webphone-lab.yml` is designed to run on a
fresh Linux runner using synthetic numbers, a loopback-only second Asterisk
process with a separately generated carrier certificate, and a fresh headless
browser. It verifies TLS contact qualification, separate encrypted endpoint
policies, unapproved browser number denial, prepare-only behavior and actual
echo RTP counters/audio energy for both browser modes. The initial
[mixed workflow](https://github.com/WSIQ838/PBX/actions/runs/52139283517) reached
the first native encrypted echo and cleared the native call legs, but timed
out waiting for browser deregistration to finish. The fixture now uses the
same bounded 45-second cleanup window as the existing native browser suite.

The expanded workflow also assigns an isolated source identity inside only
the disposable engine container's loopback interface, with an explicit
non-loopback egress refusal and local-route verification. The second Asterisk
process uses this identity for the approved TLS DID; two certificate-verified
raw SIP probes test a nonallowlisted TLS source and the allowlisted source
on the wrong WSS listener. It requires actual browser ringing only for the
approved TLS DID, bidirectional inbound echo audio and native cleanup. It
does not use a live carrier or place a paid call. The
[expanded native workflow passed](https://github.com/WSIQ838/PBX/actions/runs/52139874101/job/161226067791)
at commit `f20bded126b937290f9ee6a0b375f44918ee8676`: unapproved TLS source
401, wrong WSS listener 403, incoming echo 123/131 browser RX/TX packets,
single-line outgoing echo 122/126 and two-line outgoing echo 121/125.
These are disposable synthetic media counters; the subsequently tightened
exact-startup profile/lease gate passed [its native CI run](https://github.com/WSIQ838/PBX/actions/runs/52140507559) at `bcceb8cf9a349c2727fd7bee1587926b4500d658`. The additional mixed desk fixture must pass at the new candidate.

Still required: successful exact-head expanded native CI after subsequent changes, physical microphone and phone acceptance, real provider TLS,
SDES and DID interoperability with owner-approved test credentials, verified
firewall/NAT and provider spend controls, Windows install/upgrade/rollback
and production security review. No emergency service or general production
readiness is claimed. Follow the [release acceptance checklist](acceptance-checklist.md).
