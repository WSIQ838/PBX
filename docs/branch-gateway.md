# Private branch gateway (Linux appliance)

The standalone private branch gateway is an original, small Asterisk-based
back-to-back SIP user agent for a remote office. It is distinct from a
public internet SBC. The gateway has a fixed LAN address for local TLS
desk-phone registration and a second fixed private VPN address for
registration with the central PBX. Each desk is independently authenticated,
with separate local and upstream credentials; the central server remains
the routing and extension identity authority. Both call legs require SDES
SRTP and media is anchored at the gateway. A disconnected branch cannot
call locally around the central PBX.

This first version permits only configured internal numeric targets. It
does not enable carrier/PSTN, emergency service, arbitrary SIP URI routing,
transfer, local bypass, vendor device discovery or public NAT traversal.
The central PBX must use its private remote-phone overlay with no real
trunks. Do not use this in place of a verified emergency telephone service.

## Prepare the two sites

- Central Windows Docker host: use the existing [private remote phone
  instructions](remote-phones.md), an independently managed private VPN,
  TLS certificate matching its private VPN IP, and assigned extension
  accounts with unique SIP credentials.
- Branch: a dedicated Linux appliance with Docker Engine and host networking
  support (not Docker Desktop). A fixed RFC1918 LAN interface and different
  VPN interface must exist already; their networks cannot overlap the core
  or other branch networks. Do not run the appliance on the central host.
- Restrict the actual host firewall BEFORE launching the branch: TCP 5061
  on LAN only from approved desk-phone addresses, TCP 5061 on VPN only
  from the exact central peer, UDP 10400–10600 on the respective interfaces
  only from approved phones and the central peer. The central side needs
  its existing private TCP 5061 and UDP 10000–10200 policy. No port forwarding
  through a public router. Host networking does not itself create a firewall.
- Create a branch certificate with LAN and VPN IP SANs, secured private key,
  and a separately verified CA or certificate bundle for the central server.
  Phones must trust the branch certificate. The central TLS connection
  must be verified; no certificate-validation bypass or plaintext fallback.
  The initial line-associated inbound route requires registration to the
  central engine and a trusted exact private VPN peer. The private VPN and
  source ACL are part of the security boundary.

## Prepare privately and build

On the dedicated branch, create a protected JSON configuration outside the
repo. Example schema (use actual protected, independently generated unique
passwords of 24–128 supported characters; shown values are placeholders):

```json
{
  "core_ip": "10.77.89.1",
  "vpn_ip": "10.77.90.1",
  "lan_ip": "10.77.91.1",
  "lan_cidr": "10.77.91.0/24",
  "phones": [
    {
      "number": "101",
      "desk_password": "REPLACE-with-unique-desk-password",
      "core_password": "REPLACE-with-separate-core-password",
      "allowed_targets": ["102"]
    }
  ]
}
```

The core password must be the assigned central extension credential; the
local desk password must be different, and neither may be reused across
phones. Up to 25 phones with separately approved exact internal target
lists (up to 100 each) are supported. Review targets against the actual
central configuration; the generator does not read or change it. There
are no feature codes, external numbers, emergency numbers, implicit
patterns, or arbitrary dialplan text.

From a reviewed Linux repo checkout on the branch:

```bash
python3 tools/build_branch_gateway.py --config /srv/pbx-private/branch.json --output-dir /srv/pbx-private/generated-branch
export PBX_BRANCH_CONFIG_DIR=/srv/pbx-private/generated-branch
export PBX_BRANCH_TLS_DIR=/srv/pbx-private/branch-tls
docker compose -f compose.branch-gateway.yaml build gateway
docker compose -f compose.branch-gateway.yaml up -d --wait gateway
```

The emitted PJSIP config holds secrets, and its output directory is created
exclusively with restrictive modes. Set ownership/ACL so only the
authorized operator and the image's nonroot Asterisk runtime UID can read
each mounted file. The TLS directory contains `branch.crt`, `branch.key`
and `core-ca.pem`. Do not make live credentials world-readable. The
generator refuses existing destination directories and never starts the
container, modifies network settings or prints credentials.

Desk phone profile: selected extension, local desk password, branch LAN
IP/5061, verified TLS, compulsory SDES-SRTP, G.711 and RFC4733.
Do not register the same central extension directly from another phone
while its gateway registration is active.

## Verify and operate

Use locally authorized Docker access to the branch; no remote AMI/ARI/HTTP,
central database access or Docker socket is exposed to the container.

```bash
docker compose -f compose.branch-gateway.yaml exec gateway asterisk -rx "pjsip show registrations"
docker compose -f compose.branch-gateway.yaml exec gateway asterisk -rx "pjsip show contacts"
docker compose -f compose.branch-gateway.yaml exec gateway asterisk -rx "core show channels count"
```

For routine local monitoring, supply the exact expected extension set (no
passwords or protected config input) to the read-only aggregate probe:

```bash
python3 tools/branch_health.py --extensions 101 102
```

Use `--project` for an explicitly named standalone branch Compose project.
The command queries only the dedicated gateway, returns a timestamp,
project, expected phone count, registered upstream count, present desk
contact count and active call/channel counts, and does not print extension
identities, SIP URIs, raw CLI output or secrets. Exit 0 means all configured
upstream registrations and desk contacts are present; exit 1 means some
are absent/rejected; exit 2 means an observation is unavailable, incomplete
or outside the expected scope. A phone switched off will cause a degraded
result intentionally. Separate sequential CLI observations are not an
atomic sample, and a contact is not proof of reachability, healthy media,
TLS certificate expiry, firewall policy or real emergency service. Keep
the output local or forward it through an independently secured monitor.
This command does not apply config or restart anything. Five source tests
pass; native wrong-CA, registered desk, in-call and clean-teardown
acceptance checks were added and are awaiting CI.

Verify exact upstream registrations and local contacts. Reject wrong desk
credentials, unlisted extension destinations, plaintext media, wrong
central certificate and connections beyond the approved interfaces; validate
two-way encrypted calls, registration renewal, reconnect after VPN
interruptions, teardown and other physical-device behavior. Reconfigure only
in a controlled maintenance window, with previous credential-safe
configuration backed up and the central credential rotation/revocation
coordinated; do not leave two gateways competing for a registration.

The disposable native CI fixture prepares two separate TLS/SRTP Asterisk
engines with private host aliases, two upstream registrations, approved
internal routing across both engines, denied targets, and authenticated
synthetic media. The four source tests and YAML/shell syntax pass locally.
[Native two-engine CI passed](https://github.com/WSIQ838/PBX/actions/runs/50710924215/job/156481004812): two upstream registrations, rejection of wrong desk credential, unknown destination and plaintext media, actual central call routing, 120 authenticated matching SRTP frames in each direction and zero channels on both engines. A separately injected untrusted central certificate test is added for the next run. Real branch/VPN testing is still required before use. This implementation
does not automatically install the VPN, manage fleet transport, provision
firewall rules, support a public NAT traversal solution, provide HA,
or claim operational SBC equivalence.
