# Voxtelesys trunk preparation (lab)

This console has a provider guidance selector for Voxtelesys. Choose the
authentication method assigned to the account; there is no preset host,
credential, source network or DID. The setting is metadata and guidance,
not a different SIP protocol implementation, provider API login or automatic
configuration.

1. Obtain the assigned SIP server/port, authentication method, verified
   outbound caller ID, exact inbound DIDs, permitted inbound signaling IPs,
   and account channel capacity from the Voxtelesys portal or support. A
   registration account also needs its SIP username/password; an IP-auth
   account does not use those registration credentials.
2. In SIP trunks, select Voxtelesys and registration or IP authentication.
   Enter the account-specific values. The lab engine supports UDP carrier
   signaling only; do not use it for a carrier account requiring TLS/SRTP.
   Inbound signaling sources must be exact public IPv4 addresses or /24 or
   narrower provider CIDRs, non-overlapping across trunks.
3. Optionally configure a conservative local outbound channel cap for this
   trunk (1–10, zero disables the per-trunk cap). Keep the local and provider
   limits consistent; the existing global/per-extension admission also
   applies. This is **not** a carrier quota or an inbound-call capacity limit.
4. Prepare explicit test route permissions and exact DIDs for an isolated
   authorized lab. Save and inspect the draft. Do not register the new engine
   to the live account or replace the current phone system before a reviewed
   maintenance/cutover plan. Emergency calling is not enabled. International-format test permissions are
   default-off and additionally require the [outbound admission safeguards](outbound.md),
   an independently authorized carrier account and live interoperability acceptance.

A per-trunk local outbound group is reserved under an Asterisk mutex before
dialing when any trunk cap is enabled. If the primary has no capacity, the
attempt is denied (capacity refusal does not trigger failover). When the
existing primary Dial returns CHANUNAVAIL and the route explicitly permits
another trunk, that independent trunk's capacity is checked and the caller
channel's trunk group changes under the same mutex. Hangup releases the
channel-group reservation. The prior global admission count and duration
reservation are intentionally not refunded for a later capacity refusal.
These counts are single-engine, outbound-only, based on a channel reservation,
not the number of billable carrier legs and not provider-side enforcement.

Official provider guidance:
[Creating a SIP Registration](https://voxtelesys.com/tutorial/creating-a-registration-in-the-voxtelesys-portal),
[IP Authentication PJSIP setup](https://voxtelesys.com/tutorial/free-pbx-ip-auth-sip-trunk-setup).
These are the provider's own general platform guides; the exact account
configuration must come from the provider, and general example routing rules
are intentionally not copied. Live registration, inbound and outbound routing,
two-way audio, failover, provider capacity and spend controls require approved
provider/account/hardware acceptance. No actual Voxtelesys login, configuration
change or call was made during development.

The [native local admission test](https://github.com/WSIQ838/PBX/actions/runs/50223060355)
verified concurrent synthetic channel reservations, separate trunk capacity,
and release on hangup at revision `afb552a840`. This does not verify carrier
capacity, fallback signaling or provider billing.
