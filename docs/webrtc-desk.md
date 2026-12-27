# Mixed encrypted browser and desk-phone lab

An opt-in private-network deployment for separate browser and desk extensions.
It retains WSS/DTLS-SRTP for browsers and adds TLS 1.2/mandatory SDES-SRTP
for selected desk endpoints. It does not add a plaintext SIP transport,
a public SBC, client-certificate authentication, or automatic phone discovery.
Use a new disposable project and volumes before considering a migration.

## Configuration

Follow the [private WebRTC guide](webphone.md) for the HTTPS administration,
trusted SIP certificate/key, private browser address and ICE/RTP settings.
The desk phones use the same certificate-verified host name as browsers,
but TCP 5063, not WSS. Ensure the host name resolves to the selected private
host media IPv4 address on the phone network. The desk listener is published
only on that address; restrict it and the existing UDP media range
10000–10200 to approved private clients with the host firewall. No UDP SIP
port is exposed. Do not forward the private desk listener to the Internet.

Use Compose v2.24.4 or later. Apply the desk overlay last, keeping the same
file order for every invocation. On the Windows Docker host, run the
read-only preflight first, using the actual name of the private adapter (and
a separately prepared environment file with unique recovery token):

```powershell
.\preflight.ps1 -MixedDesk -ProjectName pbx-desk -EnvFile .env.desk -MediaInterfaceAlias "Your private adapter"
```

Add `-MixedCarrier` only if also using the separate carrier overlay. This
lab preflight requires HTTPS and the optional carrier TLS listener on
loopback, the exact RFC1918 adapter/media IP for WSS, desk TLS and RTP,
and checks existing listeners and Windows reserved port ranges. It makes
no host changes. This source check does not prove TLS certificate trust,
DNS, NAT/firewall behavior or a real Windows deployment; verify these
independently. With no carrier, for example, on Windows:

```powershell
docker compose --env-file .env.desk -p pbx-desk -f compose.yaml -f compose.webrtc.yaml -f compose.webrtc-desk.yaml config --quiet
docker compose --env-file .env.desk -p pbx-desk -f compose.yaml -f compose.webrtc.yaml -f compose.webrtc-desk.yaml up -d --build --wait admin
```

If using the separately approved [mixed carrier lab](webrtc-carrier.md),
insert `-f compose.webrtc-carrier.yaml` immediately before the desk overlay.
The carrier retains independent TLS port 5061 and its own source policy,
advertised host and CA. The WSS port must not be 5063. Do not combine with
the secure-only, UDP, private remote-phone or PostgreSQL core lab overlays.

In the administrator's Extensions page, select **Private TLS desk phone (5063)** for
each dedicated desk extension; leave browser users on the deployment
default. Save, generate the snapshot, and start the engine with the same
Compose file list. Check the exact deployment startup identity and the
WSS and desk TLS transports before use. A browser account assigned to a
desk-only extension cannot acquire a browser phone profile or lease.
Each assigned extension retains its existing single-contact limit.

## Provisioning

The extension phone-setup profile reports the correct per-extension host,
port and transport. Set a desk phone's signaling to TLS, peer certificate
verification enabled, and media encryption to mandatory SDES-SRTP; no
plaintext fallback. Use its own unique extension credential. A one-time
HTTPS enrollment supports the generic, Yealink, Grandstream and Cisco
templates; the currently fixed-port Poly template must not be used for
this mixed overlay. Actual hardware firmware compatibility is unverified.
Keep the HTTPS enrollment URL and SIP credentials private.

The dialplan enforces the encrypted signaling flag and exact local TLS
5063 listener on desk-initiated routes; it does not claim that PJSIP's
endpoint transport field binds all REGISTER requests to that port. The
different listeners must remain restricted by the network firewall.
Outbound permissions and carrier admission remain independently enforced
by the exact per-extension routes.

## Verification and remaining acceptance

Source regression covers overlay selection, invalid combinations, both
generated endpoint policies, direct internal route generation, per-device
provisioning, one-time enrollment and browser-profile denial.

The [expanded native workflow passed](https://github.com/WSIQ838/PBX/actions/runs/52144134445/job/161239679393)
at `3f7c3c57c5ab2ac39d5cd45ccf3e52173da7ac3e`:

- Two certificate-verified private desk TLS digest registrations and
  deregistrations, wrong password/certificate and plaintext offer refusal,
  100 authenticated SRTP echo frames and native channel cleanup.
- Approved carrier TLS DID inbound with 126/130 authenticated browser
  RX/TX packets, with unapproved source and wrong-listener denial.
- Direct desk-to-browser: 302 authenticated desk RX frames and browser
  RX/TX 98/98. Direct browser-to-desk: 103 authenticated desk RX frames,
  browser RX/TX 77/107, matching TLS BYE, deregistration and native cleanup.
- Single-line and two-line browser outbound carrier echo: browser RX/TX
  124/128 and 123/127 respectively, with exact route permissions and cleanup.

The earlier [mixed native run](https://github.com/WSIQ838/PBX/actions/runs/52142173525/job/161233439039)
also verified desk-initiated direct calling and both browser modes.
The reverse fixture now sends independent synthetic microphone audio,
verifies encrypted browser/desk reception independently and prioritizes
the matching TLS BYE over RTP socket closure during teardown.
The [Windows source checks passed](https://github.com/WSIQ838/PBX/actions/runs/52144134393)
at the same commit, including the read-only mixed lab preflight policy.

This is disposable Linux/Windows-runner evidence, not live carrier or
physical phone acceptance. Exact release-head checks, physical hardware
and actual browser microphones, device firmware/BLF, Windows Docker host
adapter/firewall/NAT, real Voxtelesys TLS/SDES/provider authorization and
the complete [release acceptance checklist](acceptance-checklist.md)
remain required. No production deployment, paid call or emergency
activation was performed.
