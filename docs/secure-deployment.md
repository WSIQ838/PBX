# Optional HTTPS and internal TLS/SRTP deployment

The regular `compose.yaml` remains the loopback-only UDP/HTTP lab. A separate explicit overlay, `compose.secure.yaml`, replaces both published signaling ports and requires HTTPS administration, SIP TLS 1.2, and SDES-SRTP (no optimistic unencrypted media fallback). No UDP SIP transport is generated. Asterisk refuses to start if the generated snapshot security-mode marker does not match the selected deployment mode. HTTPS and SIP use separately mounted certificates/keys.

This is an internal-only secure lab: **no carrier trunks, public internet exposure, public SBC or production service are authorized by this implementation**. Asterisk can negotiate with a compatible TLS/SRTP client when its certificate is trusted and routing is correct; that must be validated with real endpoints. The certificate must have the expected DNS name or IP in its subject alternative name. Trust the issuing CA in clients; do not disable client certificate verification.

## Prepare a separate lab

Use Docker Compose 2.24.4 or newer, a separate host or dedicated project, unused published ports and a non-overlapping Docker subnet. RTP ports are fixed and will conflict if the base lab is still running on the same bind address; do not stop a running PBX without explicit maintenance approval.

1. Create a protected certificate directory outside the repository. Supply `admin.crt`, `admin.key`, `sip.crt` and `sip.key` (PEM, certificates include chain as appropriate, matching unencrypted server keys readable only by the intended non-root container UID and host administrators). Protect private keys using appropriate host ACLs; on Linux ensure the respective container UID can read its files. Windows Docker Desktop bind-mount permissions must be checked. Do not put real private keys in Git or paste them into chat. Rotate certificates deliberately; no automatic ACME enrollment is implemented.
2. Copy `.env.example` to a private lab env file and set a fresh random `PBX_ADMIN_TOKEN`, `PBX_EXTERNAL_HOST` matching the SIP certificate, `PBX_DOCKER_SUBNET` unused by existing Docker networks, `PBX_TLS_DIR` to your protected directory, `PBX_HTTPS_PORT` (default 8445) and `PBX_TLS_SIP_PORT` (default 5061). Bind defaults to 127.0.0.1. If testing LAN devices, restrict the HTTPS/SIP/RTP binding and Windows firewall to the trusted private network or VPN; never simply forward ports from the internet.
3. Start only the administrator first:

```powershell
docker compose --env-file .env.secure -p pbx-secure -f compose.yaml -f compose.secure.yaml up -d --build --wait admin
```

4. Open the HTTPS address matching the trusted admin certificate. Sign in locally, create internal phones, and generate the TLS-only snapshot. Then start the secure engine:

```powershell
docker compose --env-file .env.secure -p pbx-secure -f compose.yaml -f compose.secure.yaml up -d --build --wait
```

5. Inspect transport, SRTP module and generated endpoint, verifying the TLS-only transport is loaded. Configure compatible phone clients for TLS signaling, trusted certificates and mandatory SDES-SRTP. Use the Phone setup profile. In the deferred live test phase confirm TLS registration, failure of plaintext SIP/media negotiation, and two-way encrypted audio. The standard overlay does not permit trunks. For separately approved TLS/SRTP trunk development, see the [additional carrier lab overlay](secure-carrier.md).
6. Keep private keys and host environment in a separate protected backup; they are not included in application configuration archives. Use the same overlay for restart/update/stop. Do not delete volumes.

The secure CI job builds an isolated stack with ephemeral self-signed test certificates, verifies HTTPS and the SIP TLS handshake with certificate verification, and checks SRTP configuration/module loading; this is not a media call test. The local readiness probe uses a socket-local HTTPS request without validating the certificate, but user clients and CI TLS handshakes validate it. No publicly reachable admin is recommended.

References: [Asterisk PJSIP transport and media encryption](https://docs.asterisk.org/Asterisk_20_Documentation/API_Documentation/Module_Configuration/res_pjsip/), [Alpine SRTP module](https://pkgs.alpinelinux.org/package/v3.24/main/x86_64/asterisk-srtp), [Compose merge and override](https://docs.docker.com/reference/compose-file/merge/).

For a separate internal desk-phone lab across an operator-provisioned private VPN, see [private VPN remote phone deployment](remote-phones.md). It keeps administration local and does not install an SBC or authorize production remote media.

## Local certificate renewal readiness

The optional standalone `tools/tls_endpoint_health.py` utility (Python with
the backend's pinned dependencies) checks the actual certificate presented
on each **local** HTTPS and SIP TLS listener. It connects only to IPv4
127.0.0.1, with independently specified distinct local ports and expected
server DNS names or canonical IPv4 identities. It intentionally never
resolves a server name or connects to a public endpoint. Supply the approved
issuing CA bundle for each service, rather than trusting an arbitrary
certificate returned by the listener.

For an already authorized, private TLS lab whose listeners are reachable on
loopback, example values (replace identities and CA paths with the reviewed
local setup):

```sh
python tools/tls_endpoint_health.py --admin-port 8445 --admin-host admin.example.invalid \
  --admin-ca /protected/admin-ca.pem --sip-port 5061 --sip-host sip.example.invalid \
  --sip-ca /protected/sip-ca.pem --warning-days 30
```

The probe verifies hostname/SAN and trust, requires TLS 1.2 or later and
returns each served leaf SHA-256, UTC expiry and remaining seconds. It
doesn't send HTTP, SIP or RTP application data. Exit 0 means both verified
leaves exceed the warning interval, 1 means verified but at least one is
near expiry, and 2 means invalid configuration, unavailable or unverified
service. Never treat a missing probe as healthy. Protect the trust bundles
and rotate deliberately; no renewal or service restart is performed.
Chain validity is checked as part of the TLS handshake, but warning time
applies only to the leaf and is not a full intermediate/root renewal or
revocation assessment. Run remote physical phone/client, network ingress,
monitoring delivery and actual renewal acceptance separately. Local
synthetic certificate fixtures cover trusted TLS, renewal warning,
unknown CA, wrong hostname, expired and CN-only certificate refusal
without sending application messages.
