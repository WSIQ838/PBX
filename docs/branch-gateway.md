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

## Stage and roll back a local branch configuration

For repeatable local changes use the protected Linux lifecycle helper
instead of overwriting a mounted configuration. It creates up to 50
independent revisions with exclusive, restrictive files and an integrity
manifest. It never copies the original input JSON into the revision,
returns a credential, calls Docker or contacts the core. Snapshot IDs are
random. The local checksum protects against accidental file changes; it is
not a signature against a malicious privileged host administrator.

```bash
# Review and stage a new operator-owned 0600 branch configuration.
python3 tools/branch_lifecycle.py --root /srv/pbx-private/branch-revisions stage --config /srv/pbx-private/branch.json
python3 tools/branch_lifecycle.py --root /srv/pbx-private/branch-revisions status
# Use the exact snapshot ID and current selection generation printed by status.
python3 tools/branch_lifecycle.py --root /srv/pbx-private/branch-revisions select --snapshot SNAPSHOT_ID --generation 0 --confirm
```

Selecting a verified snapshot only changes the local selection. It does
**not** change a running gateway. Review the files privately and give the
image's Asterisk runtime group/ACL read-only access to the selected
`pjsip.conf` and `extensions.conf` (such as 0640 with the approved group);
keep the operator as owner and never make the files world-readable.
State, manifests and input JSON must stay owner-only. Inspect the just-selected
directory and verify the current central SIP assignment. Ensure a planned
maintenance window, prevent new calls independently and verify no native
active channels before explicitly recreating the gateway:

```bash
selected="$(python3 tools/branch_lifecycle.py --root /srv/pbx-private/branch-revisions current-path)" && export PBX_BRANCH_CONFIG_DIR="$selected"
docker compose -f compose.branch-gateway.yaml config --quiet
docker compose -f compose.branch-gateway.yaml up -d --force-recreate --wait gateway
python3 tools/branch_health.py --extensions 101 102
```

Recheck actual engine status and real two-way encrypted calls; neither
selection nor Compose's uptime check proves the new configuration works.
If a candidate fails, reselect the immediately previous verified snapshot
with the current generation (example below assumes generation 2), then
explicitly recreate again in a maintenance window and retest.

```bash
python3 tools/branch_lifecycle.py --root /srv/pbx-private/branch-revisions rollback --generation 2 --confirm
selected="$(python3 tools/branch_lifecycle.py --root /srv/pbx-private/branch-revisions current-path)" && export PBX_BRANCH_CONFIG_DIR="$selected"
docker compose -f compose.branch-gateway.yaml up -d --force-recreate --wait gateway
```

A newer operator selection invalidates a stale generation. Invalid
manifests, changed bytes, symlinks, unprotected permissions and paths
outside the approved snapshot scope are refused. If the running selection
is corrupt, rollback may recover a verified previous revision without
preserving the corrupt one as another rollback target. Only explicitly
remove validated, unselected and non-rollback snapshots; old credentials
may still exist in other revisions or backups, so coordinate central and
desk credential rotation/reprovisioning and protect retained generations.
Removing a revision is logical deletion, not guaranteed forensic erasure.

The six lifecycle source tests passed. A disposable native CI sequence
now selects two configs, explicitly recreates the idle gateway, verifies
an exact added internal route in the native dialplan and restores the prior
dialplan via rollback. Native CI result and real-branch maintenance
acceptance are pending.

## Central branch fleet (optional)

The central PBX can maintain up to 50 private branch sites and show the
latest aggregate observation per site. It does not send commands, receive
SIP credentials or extension identities, access branch Docker, push
configuration, apply changes, or place a call. Site health is authenticated
self-reporting, not independent proof of the network or media path.

1. Start the central PBX with its existing private HTTPS overlay and set
   `PBX_BRANCH_FLEET=1` in its protected `.env`. Recreate only the admin
   service using the exact reviewed Compose overlay combination. The
   remote-phone overlay keeps the central admin port on loopback; this
   feature does **not** change its bind or firewall.
2. In the central administration console select **Branch gateways**. An
   administrator enrolls a site with a unique name and its expected desk
   count (1–25). The console returns a separate, random 30-day write-only
   reporting credential once. Keep it in an owner-only file on the designated
   Linux branch (mode 0600); never put it in command lines, chat, Git or logs.
   An operations account can read the dashboard but cannot enroll, rotate,
   remove or view credentials.
3. Provide an independently authorized, private, loopback-only TCP forward
   from the branch's `127.0.0.1:18445` to the central host's
   `127.0.0.1:8445` HTTPS listener. For example, if an independently
   configured SSH service and forwarding-restricted account already exist,
   use an approved SSH local forward over the private VPN. Keep both ends
   loopback-only, verify the SSH host independently, and restrict forwarding
   permission to the central admin port. Do not expose the administration
   port or accept an untrusted certificate. The publisher does not create the
   tunnel or configure SSH/VPN/firewalls.
4. Securely copy the public CA/certificate trust bundle for the central
   HTTPS listener onto the branch (not its private key). The certificate
   must validate for the literal IP `127.0.0.1` used through the tunnel.
   Run the one-shot publisher on the designated Linux appliance:

```bash
python3 tools/publish_branch_health.py   --origin https://127.0.0.1:18445   --ca-file /srv/pbx-private/central-admin-ca.pem   --credential-file /srv/pbx-private/fleet-token   --extensions 101 102
```

Use `--project` when the local gateway has a different Compose project
name. Supply the complete exact approved extension set locally; only its
count, registered upstream and desk counts, active calls/channels and UTC
sample time are sent. The publisher uses verified HTTPS, no proxy,
no redirects, and refuses non-loopback or non-HTTPS destinations. The
credential file must be a regular, owner-only file, not a symlink.

Schedule the one-shot command about once per minute with the host's
authorized scheduler; avoid overlapping processes. Exit codes 0/1/2 mean
the healthy/degraded/unavailable local observation was accepted by the
central server; exit 3 means the local configuration or publication failed.
No command is sent to the gateway by the server. The server rejects replayed
or out-of-window samples, count mismatches, inconsistent counts and reports
less than 15 seconds apart. Dashboard values clear when a sample is stale
(180 seconds), credentials expire/revoke, or the site is reconfigured. A
missing report is not proof that a site has stopped serving calls.

Use **Edit / rotate** before credential expiry or to update the site's name
or expected desk count; this immediately invalidates the old reporting
credential and clears its observation. Coordinate SIP config changes on
the branch independently. **Revoke** stops reporting without removing the
site, and **Remove** deletes the registry entry. None affects native SIP
registrations or running calls. Turning the feature off revokes reporting
credentials; portable and full-volume recovery clear the fleet registry
rather than reviving old credentials or observations. Re-enroll each site
after recovery. The encrypted full-volume archive can contain registry
metadata and credential hashes, so keep it protected.

Five focused fleet API tests and five publisher tests (including actual
loopback TLS, wrong CA/hostname refusal before sending credentials, and
redirect refusal) passed. [Native branch publication/revocation](https://github.com/WSIQ838/PBX/actions/runs/50753749834) and [HTTPS browser lifecycle checks](https://github.com/WSIQ838/PBX/actions/runs/50753749863) passed on the merged baseline. Actual
VPN/tunnel availability, unattended scheduling and physical branch
operations still require target acceptance.

## Verified local activation

The current gateway image records exact hashes of the two generated configuration
files immediately before Asterisk starts. The independent local helper compares
the protected lifecycle manifest, actual read-only mounts, boot-time hashes and
current mounted-file hashes; it also queries the running Asterisk engine and
validates the exact upstream registration scope. This is a startup-input and
registration observation, not independent proof of every media path or route.

For an existing gateway first install the reviewed new gateway image in a
maintenance window using the prior manual procedure and verify one known
selected lifecycle snapshot. Old images have no startup marker and are refused.
The helper only operates on the local Linux Docker socket, one exact Compose
project and existing healthy gateway, without building or pulling images.
Use the same approved local TLS directory and lifecycle root.

```bash
python3 tools/branch_apply.py --root "$LIFECYCLE_ROOT" --project "$PROJECT" \
  --tls-dir "$PBX_BRANCH_TLS_DIR" verify --generation "$GENERATION"
# Review the new snapshot and select it explicitly first using branch_lifecycle.
# Stop new calls using your independently approved maintenance procedure.
python3 tools/branch_apply.py --root "$LIFECYCLE_ROOT" --project "$PROJECT" \
  --tls-dir "$PBX_BRANCH_TLS_DIR" apply --generation "$SELECTED_GENERATION" \
  --confirm-idle-maintenance
```

The apply command verifies the previously selected running snapshot, checks for
zero current calls/channels twice, refuses a retagged image, recreates only the
gateway, and waits for the selected startup hashes and full upstream
registration count. A newly arriving call between observation and recreation
is still possible; the local operator must independently enforce an idle
maintenance window. Already applied snapshots are verified without restart.
If verification fails, no second recreation or automatic rollback occurs.
Review the exact local state and use a deliberate lifecycle rollback followed
by the same confirmed apply procedure, or manually recover the gateway if its
state cannot be verified. Do not treat failure as proof that the old process
is still running. No Docker socket is mounted in the central PBX or exposed
over a network.

### Report verified startup to the private fleet

Optionally add the two verification flags to the existing one-shot Linux
health-publisher command. All other publisher requirements (private forwarded
HTTPS origin, trusted CA bundle, protected health credential, exact extension
scope, and rate/freshness limits) remain unchanged.

```bash
python3 tools/publish_branch_health.py --origin "$FLEET_ORIGIN" \
  --ca-file "$FLEET_CA" --credential-file "$HEALTH_TOKEN_FILE" \
  --project "$PROJECT" --extensions 101 102 \
  --lifecycle-root "$LIFECYCLE_ROOT" --tls-dir "$PBX_BRANCH_TLS_DIR"
```

The optional receipt contains only the opaque locally verified snapshot ID and
selection generation; the existing aggregate counts come from the same local
observation. The exact selected extension set must match the supplied local
scope. When startup verification fails, the publisher sends an unavailable
observation without a receipt (exit 2); this clears prior evidence if the
publication succeeds. A publication failure cannot clear the central report
immediately, but the usual 180-second staleness limit removes evidence.
A normal health-only observation also clears it. Revocation, expiration,
rotation and restore continue to invalidate evidence. The central administrator
can compare the receipt with the active package ID; a matching receipt is a
branch-reported startup observation, not remote attestation or proof of media,
desk-phone registration, or successful carrier calls. Rollback reports the
restored snapshot and the new generation. No config hashes, raw CLI output,
extension numbers, container identities, or secrets are transmitted.

### Optional systemd monitoring timer (Linux)

The repository includes a one-shot verified-startup monitor and an opt-in systemd
timer. It publishes health/receipt data only; it never selects, applies,
retrieves, rolls back, or restarts any configuration. Use it on a reviewed
Linux branch host, after manual verification and an independently managed
private TLS tunnel are working. It is not a Windows service or central command
channel.

The sample units assume a dedicated local `pbx-branch` account and group, a
root-controlled copy of the reviewed repository at `/opt/pbx`, and the normal
local Docker socket group `docker`. The service account must own the existing
lifecycle root and protected monitor/credential files. **Docker socket access
is equivalent to host administrator access**; restrict this account to an
approved appliance administrator. Do not expose the socket or mount it into
the central PBX. Adapt paths and the account only after reviewing the units.
The root-controlled code must not be writable by the service account.

Create the monitor directory with owner-only permissions. As the service
account, place the following JSON at
`/var/lib/pbx-branch/monitor/monitor.json` (mode 0600, parent mode 0700),
using actual local paths and exact enrolled extension scope. No raw credential
belongs in this file.

```json
{
  "format": 1,
  "origin": "https://127.0.0.1:18445",
  "ca_file": "/var/lib/pbx-branch/trust/central-ca.pem",
  "credential_file": "/var/lib/pbx-branch/monitor/health-token",
  "project": "pbx-branch",
  "extensions": ["101", "102"],
  "lifecycle_root": "/var/lib/pbx-branch/lifecycle",
  "tls_dir": "/var/lib/pbx-branch/tls"
}
```

After preparing the account, scope and protected files, first run one
observation manually as that same account. Confirm its result in central fleet.
The provided service units are examples for explicit administrator installation.

```bash
sudo -u pbx-branch /usr/bin/python3 /opt/pbx/tools/branch_monitor.py \
  --config /var/lib/pbx-branch/monitor/monitor.json
sudo install -m 0644 /opt/pbx/branch/systemd/pbx-branch-monitor.service /etc/systemd/system/
sudo install -m 0644 /opt/pbx/branch/systemd/pbx-branch-monitor.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now pbx-branch-monitor.timer
systemctl list-timers pbx-branch-monitor.timer
sudo journalctl -u pbx-branch-monitor.service -n 20 --no-pager
```

The timer runs once 45 seconds after boot and 60 seconds after each completed
invocation, with no overlapping systemd runs. Exit 0 is healthy; 1/2 mean a
degraded/unavailable observation was published and must be reviewed centrally;
3 means the report was refused and systemd records failure. A timed-out or
failed publication cannot instantly clear an earlier report, which instead
expires at the central freshness limit. The service timeout is 150 seconds:
a concurrent maintenance lock may cause a timeout, so schedule maintenance
independently and expect stale status during long operations. To disable only
reporting, run `sudo systemctl disable --now pbx-branch-monitor.timer`. This does
not alter the gateway or cancel a separately running service invocation.
Five source tests cover strict configuration and timer policy; real boot,
tunnel and appliance scheduler acceptance remain required.

## Encrypted central configuration delivery (optional)

This is an administrator-approved **pull-to-stage** workflow, not a remote
shell, public SBC, central automatic apply, or a SIP credential rotation
mechanism. It depends on the private fleet and the independently managed HTTPS
loopback tunnel described above. An administrator runs the preparation CLI on
a protected Linux workstation; a local branch operator retrieves and verifies
the package. Neither operation restarts Docker. Enable both host settings
`PBX_BRANCH_FLEET=1` and `PBX_BRANCH_DELIVERY=1` only in the private HTTPS
deployment, then deliberately recreate the admin service in a maintenance
window. Delivery is disabled by default.

Install the repository's pinned `cryptography` dependency in a dedicated
operator-side Python virtual environment. The delivery tool intentionally
stores key files, retrieval tokens, configuration input and encrypted package
files as owner-only regular files; do not pass secrets in command-line
arguments, log them or commit them to Git. Store files outside the checkout in
an owner-only local directory. Use independent X25519 recipient keys per site
and an independently verified Ed25519 signing public key. The signing
private key stays on the approved workstation, the recipient private key
stays on the approved branch; only the verified public keys cross between
them. Do not use the TLS private key for either purpose.

### Prepare and publish

The examples use shell variables pointing to existing protected files and the
actual site identifier from the fleet. Copy only the public key files using
an independently authenticated channel and verify their fingerprints.
Run **keygen** on the indicated separate machines, not on the center:

```bash
# Branch operator: generate the private recipient key and public copy.
python3 tools/branch_config_delivery.py keygen --kind recipient \
  --private "$BRANCH_RECIPIENT_KEY" --public "$BRANCH_RECIPIENT_PUBLIC"
# Approved workstation: generate signing key and public copy.
python3 tools/branch_config_delivery.py keygen --kind signer \
  --private "$SIGNING_KEY" --public "$SIGNING_PUBLIC"
```

Use the protected current admin/recovery bearer credential in a file, never
on the command line. The central admin console stays bound to loopback.
`ORIGIN` is your explicit locally forwarded HTTPS origin.

```bash
# List current fleet/delivery versions (metadata only).
python3 tools/branch_config_delivery.py list --origin "$ORIGIN" \
  --ca-file "$CA_FILE" --credential-file "$ADMIN_TOKEN_FILE"
# Enroll: use the exact site version and current delivery revision (0 initially).
python3 tools/branch_config_delivery.py enroll --origin "$ORIGIN" \
  --ca-file "$CA_FILE" --credential-file "$ADMIN_TOKEN_FILE" \
  --site "$SITE_ID" --site-version "$SITE_VERSION" --revision 0 \
  --recipient "$BRANCH_RECIPIENT_PUBLIC" --signer "$SIGNING_PUBLIC" \
  --output "$RETRIEVAL_TOKEN_FILE" --confirm
# Obtain the current local selection generation from the branch's lifecycle status.
# Seal the reviewed protected gateway JSON (never sent in plaintext).
python3 tools/branch_config_delivery.py seal --config "$REVIEWED_CONFIG" \
  --site "$SITE_ID" --generation "$LOCAL_GENERATION" \
  --recipient "$BRANCH_RECIPIENT_PUBLIC" --signer "$SIGNING_KEY" \
  --ttl 3600 --output "$CAPSULE_FILE"
# Stage the encrypted artifact at the exact delivery revision returned by enroll.
python3 tools/branch_config_delivery.py stage --origin "$ORIGIN" \
  --ca-file "$CA_FILE" --credential-file "$ADMIN_TOKEN_FILE" \
  --site "$SITE_ID" --site-version "$SITE_VERSION" --revision 1 \
  --capsule "$CAPSULE_FILE" --confirm
```

Transfer the retrieval token to the designated branch through an independently
protected channel, with the pinned signer public key. It is separate from the
write-only fleet reporting credential and cannot read admin state or another
site. Central stores one signed ciphertext per site (96 KB maximum capsule,
64 KiB maximum plaintext, expiration at most 24 hours and never beyond the
enrollment). It checks the enrolled keys, phone count and site before
publishing. The signature authenticates the encrypted payload and metadata;
the central server has no private recipient key and cannot decrypt it.

### Retrieve and select locally

```bash
python3 tools/branch_config_delivery.py pull --origin "$ORIGIN" \
  --ca-file "$CA_FILE" --credential-file "$RETRIEVAL_TOKEN_FILE" \
  --site "$SITE_ID" --phones "$EXPECTED_PHONES" --root "$LIFECYCLE_ROOT" \
  --recipient "$BRANCH_RECIPIENT_KEY" --signer "$SIGNING_PUBLIC" --confirm
python3 tools/branch_lifecycle.py --root "$LIFECYCLE_ROOT" status
```

Pull verifies the exact loopback TLS origin, certificate, independent
authorized signer, recipient, site, expected phone count, timestamp, and
configuration generation; it refuses proxy and redirect use. Decrypted JSON
exists transiently in memory and is validated/rendered to protected Asterisk
configuration files without plaintext temporary JSON. The capsule identifier
becomes the snapshot ID; repeat retrieval of the same current package is
idempotent. A changed local selection generation or expired signed package
cannot be newly selected. To apply, independently review the new staged
configuration, confirm idle channels and coordinated upstream credentials,
then follow the explicit `select` and Compose recreation procedure above.
An explicitly selected prior snapshot can be rolled back locally even after
its original package expiry. Withdrawal/revocation cannot delete or
deactivate a package already retrieved; do not confuse central delivery
availability with a native engine receipt.

Admin **Branch gateways → Encrypted configuration delivery** displays only
delivery metadata and supports withdrawal and retrieval revocation. Use the
CLI with the exact current revision and explicit confirmation to rotate keys
or stage another capsule. A new or rotated fleet enrollment, feature disable,
portable restore and full-volume restore invalidate grants and clear central
queued packages. On recovery re-enroll the site and issue fresh retrieval
credentials. Encrypted backups or historical storage may retain ciphertext
and hashes; protect them. The implementation does not rotate desk/core SIP
credentials, provide automated deployment orchestration or certify real site
network or production acceptance. Use only in a controlled private lab until
reviewed. Eight focused tests and all 307 local Python tests passed. [Native two-engine
delivery and rollback](https://github.com/WSIQ838/PBX/actions/runs/50851565683/job/156949694351) and [browser grant metadata/revocation](https://github.com/WSIQ838/PBX/actions/runs/50851565618/job/156949694714) passed on the initial delivery revision. The corrected unrelated secure-carrier fixture requires its own native rerun.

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
does not automatically install the VPN, establish the independently managed fleet tunnel, provision
firewall rules, support a public NAT traversal solution, provide HA,
or claim operational SBC equivalence.
