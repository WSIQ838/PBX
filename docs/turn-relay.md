# Optional private WebRTC TURN relay

The base private WebRTC overlay continues to use its existing static ICE mapping.
This separate overlay adds operator-managed **TURN over TLS/TCP**, not a public
remote-access service or an SBC. It only supplies relay credentials to an HTTPS
session belonging to an assigned extension, after the current generated
WebRTC profile is available. SIP.js uses the returned ICE servers and policy.
No production relay is installed or exposed by this repository. The isolated CI fixture starts a short-lived restricted relay solely on a disposable runner.

## Prepare a restricted relay

Use a reviewed coturn deployment on a separately administered host accessible
to the browser and able to reach the PBX's private media address. Use a
DNS hostname and browser-trusted certificate, a high-entropy independently
generated URL-safe ASCII shared secret (32–128 characters), TLS listener
5349/TCP, time synchronization, and a firewall allowing only the intended
client network. Do not reuse the SIP or admin credential.

The following is a **configuration outline**, not a ready-to-deploy public
relay. Replace the documentation-only addresses, certificate files, secret,
and realm with actual approved values in a protected configuration file.
The relay address is distinct from the PBX media address. Set a narrow relay
port range sized for your lab and allow relay traffic solely to the
PBX host's UDP media range 10000–10200; deny all other relay egress.
Review coturn's current configuration and supported options before starting it.

```ini
listening-ip=192.0.2.10
relay-ip=192.0.2.10
tls-listening-port=5349
realm=turn.pbx.example
cert=/protected/turn-cert.pem
pkey=/protected/turn-key.pem
use-auth-secret
static-auth-secret=REPLACE_WITH_GENERATED_SECRET
no-udp
no-tcp
no-dtls
no-tcp-relay
no-cli
no-multicast-peers
no-stun
no-tlsv1
no-tlsv1_1
denied-peer-ip=0.0.0.0-255.255.255.255
denied-peer-ip=::-ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff
allowed-peer-ip=192.0.2.20
min-port=49160
max-port=49200
user-quota=4
total-quota=20
```

Check deny/allow precedence and firewall behavior with synthetic traffic: the
only allowed peer is the approved PBX media IP. Keep loopback peers prohibited (do not enable coturn's allow-loopback-peers option). The TURN daemon and network
firewall must both deny all other destinations (including private infrastructure,
loopback, DNS, metadata and link-local services), and deny other client networks.
TURN TLS protects the browser-to-relay connection; PBX media still uses
DTLS-SRTP. Neither a relay connection nor a token proves SIP registration
or media success. Keep logs private and do not expose a management interface.

## Enable this overlay

Follow [the WebRTC lab](webphone.md) first. In its protected environment file
set the following and protect the shared-secret file using host OS permissions
(the container admin UID must be able to read the file):

```dotenv
PBX_TURN_URL=turns:turn.pbx.example:5349?transport=tcp
PBX_TURN_SECRET_FILE=C:/PBX-private/turn-secret.txt
PBX_TURN_RELAY_ONLY=1
```

Use the same secret as the relay; the text file contains just the secret, not
the variable name. The admin service alone mounts it read-only. Do not put
the secret in the URL, environment, repository or generated configuration.
Default relay-only mode refuses direct ICE paths; only set the policy to 0
after reviewing the direct connectivity implications.

Use the same project and set of overlays for each command in the private lab:
```powershell
docker compose --env-file .env.webphone -p pbx-webphone -f compose.yaml -f compose.webrtc.yaml -f compose.webrtc-turn.yaml up -d --build --wait admin
```

Generate the matching snapshot in the console, then start the engine with
the same reviewed overlay list. Changing the network configuration requires
regeneration and controlled apply. The profile returns a per-extension
timestamped REST credential valid for approximately one hour. The browser
fetches a fresh profile on Connect; credentials are not persisted in browser
storage. Revoking a portal session prevents further issuance but cannot
immediately revoke a previously issued TURN credential; emergency revocation
requires relay-side secret rotation and allocation termination. Rotate the
secret on both systems together and recreate the admin container.

## Acceptance still required

Source/API tests check policy, expiry, HMAC credential construction, assigned
user scope and the HTTPS snapshot gate. A new disposable GitHub Actions fixture tests actual coturn TLS trust, REST allocation and release, approved/denied peer permissions, expired credentials and dedicated-UID guards for wrong destination/port. It then repeats real portal browser echo with relay-only ICE and checks the selected private relay candidate, DTLS-SRTP counters and native channel/contact removal. The [first native restricted relay workflow](https://github.com/WSIQ838/PBX/actions/runs/50441189896) passed protocol, ACL, expiry and firewall checks, but its browser relay-only dialog ended before media. The [follow-up run](https://github.com/WSIQ838/PBX/actions/runs/50441662147) independently confirmed browser ICE error 701 before SIP. The [revised disposable job passed](https://github.com/WSIQ838/PBX/actions/runs/50442084691) with a true-loopback TLS listener and distinct non-loopback relay address, resolving the fixture's Chromium socket/interface failure without disabling TLS verification. The actual web phone selected a TLS TURN relay candidate, received 100 and sent 101 synthetic media packets with rising received energy, and verified native call teardown and deregistration. The [subsequent browser run](https://github.com/WSIQ838/PBX/actions/runs/50442834034) passed direct echo, but the relay phase reported a peer-reflexive selected candidate despite relay-only gathering. A revised native gate blocks direct UDP from non-relay processes to the exact fixture engine media ports, counts actual coturn UID media packets during the echo window, and requires actual gathered relay allocation within the private range and selected relay address, with browser-reported TLS metadata. A peer-reflexive statistic alone is insufficient evidence. The [first strengthened run](https://github.com/WSIQ838/PBX/actions/runs/50443361889) verified direct-path denial and TLS allocation, then failed parsing the firewall counter table. The revised gate reads exact machine-readable iptables-save counters with focused parser tests; [Follow-up run](https://github.com/WSIQ838/PBX/actions/runs/50538307765) verified 103 coturn media egress packets with direct UDP blocked and exact selected relay address/TLS URL, but the selected peer-reflexive port fell outside the configured allocation range. The new gate validates the original gathered relay allocation and actual selected TLS path separately; it never accepts an arbitrary candidate solely because policy is relay-only. [Corrected native run passed](https://github.com/WSIQ838/PBX/actions/runs/50538658608) with 101 RTP packets each direction, 105 independently counted relay egress packets, TLS metadata, direct UDP denial, gathered allocation in the approved range, visible diagnostics and native teardown. Actual production relay, off-LAN connectivity, browser trust rollout, sustained workload, reconnection and rotation remain unverified. Do not use this overlay for
public access, emergency calling or production operation until independently
reviewed and accepted. No STUN fallback, public signaling, SBC, mobile push
or general-purpose relay is included.

Reference: [coturn project and configuration](https://github.com/coturn/coturn).
