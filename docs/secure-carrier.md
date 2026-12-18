# Separate TLS/SRTP carrier lab

The base mode continues to accept UDP trunks only. The standard
[secure phone overlay](secure-deployment.md) and WebRTC overlay reject
all trunks. Use a third Compose file only in a deliberately isolated lab
after confirming your carrier supports TLS 1.2 signaling and mandatory
SDES-SRTP with PCMU/PCMA. The project does not implement mutual TLS,
DTLS-SRTP carrier trunks, mixed-security failover, or NAT/SBC acceptance.

1. Prepare the internal TLS lab certificates and separate reviewed .env
   described in the secure deployment guide. Add `carrier-ca.pem` to
   the protected TLS directory: an approved PEM bundle of the trust
   anchors needed to validate the particular carrier's TLS server.
   Obtain trust anchors through the provider's documented process, not
   from an unverified server connection. Asterisk needs read access.
2. Review the approved SIP server DNS name, port, authentication method,
   verified caller ID and explicit inbound public IPv4 ranges. A TLS
   trunk requires a fully qualified DNS identity. Provider inbound
   identity is still based on the configured source-IP allowlist; this
   is not client-certificate authentication. Do not broaden firewall or
   source ranges to make registration succeed.
3. Start only the separate administrator using:

```powershell
docker compose --env-file .env.secure -p pbx-secure-carrier -f compose.yaml -f compose.secure.yaml -f compose.secure-carrier.yaml up -d --build --wait admin
```

4. Create each trunk with **TLS / mandatory SRTP**, the provider-approved
   hostname and port, and explicit authorization. All trunks including
   failover must use TLS/SRTP. The admin rejects mixed/incorrect transport
   policies; a changed security mode requires re-entering credentials.
   Generate and review the snapshot. Only after approved test-account
   authorization start the engine with the same overlays.
5. The engine refuses a snapshot generated with a different carrier
   opt-in and requires the CA bundle and SIP certificate/key before
   startup. It loads only TLS signaling, SIPS contact/registration URIs,
   server certificate verification and mandatory SDES-SRTP. Do not
   configure fallback to unencrypted media or a plaintext transport.

Use the existing exact-route, local capacity and duration safeguards.
Verify certificate trust/name, registration or outbound digest, provider
DID/source behavior, encryption in both media directions, and failover
on a segregated test account before any cutover. The isolated Docker
fixture attempts only synthetic TLS OPTIONS to a loopback peer. It does
not prove a real carrier's SIP negotiation, actual SRTP or NAT path.
Do not publicly expose the admin, bypass certificate checks, or make
live paid/emergency calls as an automated test.

Reference: [PJSIP transport selection](https://docs.asterisk.org/Configuration/Channel-Drivers/SIP/Configuring-res_pjsip/PJSIP-Transport-Selection/), [PJSIP configuration](https://docs.asterisk.org/Latest_API/API_Documentation/Module_Configuration/res_pjsip/).
