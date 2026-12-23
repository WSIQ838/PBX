# Windows laboratory deployment

## Safe defaults and ports

| Service | Default host binding | Purpose |
|---|---|---|
| Admin | 127.0.0.1 TCP 8085 | Local configuration |
| SIP | 127.0.0.1 UDP 5060 | PJSIP registration and signaling |
| RTP | 127.0.0.1 UDP 10000–10200 | Audio, small lab range |

No router rules, OS settings or Windows firewall rules are changed by this project. Before starting the base stack, the fresh-only `install.ps1` checks for project/container/volume/network collisions and runs the non-mutating preflight. The [controlled upgrade helper](windows-upgrade.md) handles the supported existing base layout separately. A partial start is not a fresh install: preserve the resources and inspect Compose logs, then use a reviewed recovery procedure. With an initialized .env, run `.\preflight.ps1` on its own to inspect port conflicts and Windows reservations without starting containers. The check requires a local Windows Docker Desktop named-pipe context, explicit IPv4 mappings, and permission to read Windows network tables. It recognizes matching bindings already published by running services in the selected Compose project. It cannot guarantee a future bind, firewall behavior, or remote-engine reachability. It checks the base Compose configuration by default. The explicit private remote-phone mode additionally checks the dedicated secure overlay and exact VPN adapter: see [remote phones](remote-phones.md). Other optional overlays are not checked. If ports collide with an existing PBX, do not stop that PBX; select a non-conflicting SIP port and admin port in `.env`. The RTP range is fixed at this milestone so a competing deployment needs a separate host/IP with no binding collision, or a coordinated change in both Compose and rtp.conf. The Docker subnet can be configured if it conflicts with an existing network.

## Internal call validation

Start with loopback. On the same Windows host, create two separate SIP client accounts with the configured credentials. Test registration, incoming/outgoing extension-to-extension, correct caller ID, call termination, and two-way audio. Verify actual endpoint/contact output:

```powershell
docker compose exec asterisk asterisk -rx "core show version"
docker compose exec asterisk asterisk -rx "module show like pjsip"
docker compose exec asterisk asterisk -rx "pjsip show contacts"
docker compose exec asterisk asterisk -rx "pjsip show transports"
docker compose exec asterisk asterisk -rx "dialplan show phone-101"
```

Asterisk must actually load PJSIP and the expected contexts. A healthy container is not proof of working telephony.

## LAN and carrier test planning

To connect a LAN hardware phone, first confirm loopback operation. Configure the host with a stable LAN address. Change `PBX_BIND_IP` from loopback to the specific Windows LAN address and set `PBX_EXTERNAL_HOST` to the address that the client can actually reach. Do not assume that the Docker internal address, LAN address and public address are interchangeable. Recreate the services after changes to .env, regenerate a snapshot (the new network variables are read on the admin container's start), then restart Asterisk in a maintenance window. The web admin remains bound to loopback.

With Docker Desktop the Linux engine runs inside a VM with additional NAT; the published SIP port and RTP range must be reachable at the signaling/media addresses advertised in SIP/SDP. A consumer router or Docker proxy may rewrite source IP, which is incompatible with an inbound IP-identified carrier unless the same actual provider identity is preserved/verified. **Do not work around a source IP mismatch with a wildcard, Docker gateway address or unauthenticated inbound context.** If Windows networking cannot preserve the necessary reachability/source details, use a dedicated Linux VM with appropriate networking. LAN + internet simultaneous access may require different NAT architecture (such as split signaling/media transport, SBC and/or hairpin routing), not provided by this build.

Only after successful internal tests, verify network design, firewall/policy and carrier settings before externally connecting the lab. Prefer a separate test SIP trunk and DID. Do not change an existing production trunk or route until the acceptance gate passes.

## Voxtelesys trunk

Retrieve the exact settings from your Voxtelesys portal/support. Do not guess SIP server, inbound IPs, DID format or trunk type. Use only your assigned caller ID; if registration mode, provide the designated username and password. If IP-auth mode, confirm the correct public IP is authorized on the carrier side. The console requires explicit provider public IPv4 source networks (/24 or narrower); IPv6 and TLS are not yet supported. If the carrier uses wider networks or requires special routing, this limitation must be addressed before testing.

1. Open SIP trunk, choose your verified authentication mode, supply assigned SIP host/port, caller ID, and all provider-approved inbound addresses; registration mode also needs credentials and optionally the provider-confirmed Contact user.
2. Save, generate, then restart Asterisk. For registration:

   ```powershell
   docker compose exec asterisk asterisk -rx "pjsip show registrations"
   docker compose exec asterisk asterisk -rx "pjsip show endpoint carrier"
   ```

   For IP authentication, there is no registration to show; check the actual endpoint and verify provider-side IP authorization and reachability.
3. Configure a single exact inbound DID to the intended lab extension. Confirm the actual SIP Request-URI number matches the configured DID, including plus sign, country code and formatting.
4. For outbound calls, enable just one authorized, non-emergency North American test number for one extension, using the destination format specified by Voxtelesys. Confirm both allowed and denied destinations behave correctly. The dialplan has no catch-all route.
5. Test inbound and outbound two-way audio, DTMF, caller ID, hangup and repeated registration; check carrier call records for unwanted charges. Restrict the provider spend/route limits independently.
6. Stop if source IP verification, signaling or audio is incorrect. Do not enable general dialing, production DIDs, encryption claims or emergency calling.

## Restore and rollback

Use the documented [encrypted configuration backup](backup.md) and [offline all-volume recovery](volume-recovery.md) procedures to record settings privately and back up Docker named volumes securely before upgrades; do not export credentials into the repository. Deleting a route and saving does not alter the running engine until the new configuration is generated and applied. Restarting Asterisk interrupts calls. Check the newly loaded endpoints/routes afterward.

## Acceptance gate (not yet executed)

- [ ] Windows Docker Desktop builds both images; both services start after reboot.
- [ ] Correct volume ownership and persistence after container recreation.
- [ ] No unrelated services or host ports disrupted.
- [ ] Asterisk has required SIP, Dial and codecs modules and parses all generated settings without errors.
- [ ] Two local extensions register and exchange bidirectional audio.
- [ ] Configuration edit, regeneration and controlled restart update the correct routes.
- [ ] Voxtelesys test registration or IP authentication confirmed.
- [ ] Authentic carrier inbound request routes only its authorized DID.
- [ ] Exact outbound test works, unapproved numbers fail, provider-side controls verified.
- [ ] Encrypted signaling/media, authorization, emergency calling, backup and recovery, operational supervision tested before production use.
