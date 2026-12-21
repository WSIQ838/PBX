# Private VPN desk-phone deployment (internal lab)

The optional remote-phone overlay gives an internal desk phone or branch
router a fixed PBX signaling and media address across an **independently
managed private VPN**. It is not a proprietary SBC, public SIP proxy, general
NAT relay or VPN installer. No public SIP exposure, carrier configuration or
production remote service is enabled by this overlay. Browser WSS/TURN uses
its separate deployment. The base loopback PBX is unchanged.

## Prepare an isolated deployment

1. Use a maintained VPN with individually authorized clients/sites, such as
   a WireGuard tunnel managed by your networking team. Phones without a VPN
   client can sit behind an approved branch router which routes the private
   PBX address through the tunnel. Do not forward SIP or RTP on a public
   interface or turn off the firewall. Verify the VPN subnets and Docker
   subnet do not overlap.
2. Reserve a stable RFC1918 IPv4 address assigned to the PBX host's dedicated
   VPN adapter. Do not use the host LAN, WAN, wildcard, loopback or Docker
   bridge address. This overlay fixes SIP TLS at 5061 and the RTP range at
   UDP 10000–10200 on that exact address. The HTTPS administrator is bound
   only to 127.0.0.1 TCP 8445 (or the selected local HTTPS port). The same
   private VPN IP is configured as the SIP external address and explicitly
   advertised by the remote endpoint SDP profile; the RTP socket remains
   bound to a container-local interface. The application validates
   the secure deployment identity, private IP and non-overlap with Docker
   and refuses secure-carrier mode; Asterisk also rejects a snapshot
   generated for a different VPN bind or the ordinary TLS deployment.
3. Reserve a separate disposable Compose project, unused host bindings and
   a non-overlapping Docker subnet. Do not disrupt an existing PBX. Follow
   [secure deployment](secure-deployment.md) to provide protected TLS keys
   and certificates. The SIP certificate must contain the VPN address as
   an IP subject alternative name; the admin certificate must match the
   loopback address used to manage the separate lab. Distribute the trusted
   CA only to authorized phones; do not disable certificate checks.
4. In a protected `.env.remote` copied from `.env.example`, set a unique
   random administration token, `PBX_VPN_BIND_IP`, `PBX_DOCKER_SUBNET` and
   `PBX_TLS_DIR`. Set the HTTPS port if needed. Use the Windows preflight
   with the **actual independently managed VPN adapter alias**:

```powershell
.\preflight.ps1 -RemotePhones -VpnInterfaceAlias "Your VPN Adapter" -EnvFile .env.remote -ProjectName pbx-remote-lab
```

The preflight is read-only: it checks the exact expected port mappings,
the selected adapter's assigned IPv4 address, existing listeners and
Windows reservation conflicts. It does not provision the VPN, create
firewall rules or prove that only authorized VPN peers can reach the ports.
The network administrator must independently review Windows Firewall and
Docker/Hyper-V firewall policies for the actual Docker Desktop version and
deny other networks. Docker Desktop uses its host backend for traffic; a
private IP bind alone is not proof of an inaccessible public or routed
interface. See [Docker port publishing](https://docs.docker.com/engine/network/port-publishing/)
and [Docker Desktop networking](https://docs.docker.com/desktop/features/networking/).

5. After the isolated readiness and access controls are reviewed, start only
   the admin service using the same overlay order:

```powershell
docker compose --env-file .env.remote -p pbx-remote-lab -f compose.yaml -f compose.secure.yaml -f compose.remote-phone.yaml up -d --build --wait admin
```

Open the local HTTPS admin interface, create two synthetic internal
extensions and generate the configuration. Then start the engine with
the same project and overlays. Never layer the carrier, UDP or public
WebRTC overlays into this internal-only configuration.

```powershell
docker compose --env-file .env.remote -p pbx-remote-lab -f compose.yaml -f compose.secure.yaml -f compose.remote-phone.yaml up -d --build --wait asterisk
```

6. In the Phone setup page, use the generic or approved vendor profile for
   your phone. Only certificate-verified SIP TLS 5061 and compulsory SDES-SRTP
   are enabled, with existing symmetric RTP/contact rewriting and no
   direct media. Do not forward the admin HTTPS interface to the phones.
   Provisioning is performed locally and transported out-of-band to the
   authorized person/device.

## Acceptance before production

The disposable automated test uses a Linux runner-only private host alias,
not a real VPN. It checks exact published mappings, certificate verification,
wrong-password denial, two authenticated TLS SIP registrations and
deregistrations and the native mandatory SRTP endpoint policy. [The isolated native test](https://github.com/WSIQ838/PBX/actions/runs/50685528723) and [Windows preflight source checks](https://github.com/WSIQ838/PBX/actions/runs/50685528714) passed at revision `4f19cd39bb8c23d46e84c13b2c249ec9aaf5d0b6`. No carrier
calls or physical device actions are involved. The expanded fixture also
rejects plaintext-only SDP, tests actual authenticated encrypted PCMU echo
using the distro SRTP library, and requires native channel teardown. [Native run passed](https://github.com/WSIQ838/PBX/actions/runs/50704848733/job/156461893333) at `43d7fc3f345f30e4747eeb55be5427819cae3c6f` with 100 authenticated PCMU echo frames, plaintext-offer rejection and native teardown.

On the actual Windows host and authorized remote sites, still verify:

- Remote private route, adapter and firewall scope; reject phones from
  unauthorized VPN peers, LAN/WAN/public paths and other host addresses.
- Unique credentials, trusted TLS certificates and no plaintext UDP SIP or
  unencrypted RTP fallback; actual bidirectional SRTP audio, DTMF, incoming
  calls, hangup, re-registration after VPN interruption and device changes.
- VPN reconnect, branch NAT/routing, jitter/loss, overlapping subnets,
  capacity and incident recovery. No external or emergency calling until
  a separate supported provider and emergency-routing design is validated.

This mode deliberately does not configure a VPN/SBC or claim production
security; external calls, public SIP forwarding, multi-site SBC appliance
management and resilient remote media remain outside this isolated
development feature.

For sites needing independent local desk credentials and a separate private SIP relay rather than direct VPN phones, see the optional [Linux branch gateway appliance](branch-gateway.md). It requires its own explicit private LAN/VPN addresses and acceptance, not public SIP forwarding.
