# SIP carrier setup (development lab)

The provider selector supplies account-specific guidance. The engine does
not log into carrier portals or infer a provider hostname, credential,
permission, DID or IP range. Do not configure a production carrier before
an approved lab and migration plan. The base mode uses UDP. A separate explicitly enabled [TLS/SRTP carrier lab](secure-carrier.md) supports only mandatory SDES-SRTP over TLS signaling; live carrier compatibility is unverified. Do not use this build for an account requiring unsupported authentication or media.

## Select an authentication method

| Mode | Outbound signaling | Inbound identity |
| --- | --- | --- |
| Registration | REGISTER and outbound digest authentication | Explicit provider IPv4 source allowlist |
| IP | No REGISTER or SIP credentials | Explicit provider IPv4 source allowlist |
| INVITE digest | Outbound digest challenges, no REGISTER | Explicit provider IPv4 source allowlist |

Use the assigned host/port, confirmed caller ID and inbound addresses.
An outbound firewall/ACL, actual registration or digest challenge and
correct inbound DID presentation must be verified separately. Inbound
provider sources are public IPv4 addresses or globally routable /24 or
narrower networks, unique across trunks. A permitted source is not a
substitute for a provider's account authorization. Providers using shared
inbound signaling ranges cannot be configured as separately identified
trunks with those overlapping ranges in this engine.

- **Voxtelesys:** follow the [account preparation guide](voxtelesys-setup.md).
- **Twilio Elastic SIP Trunking:** choose IP or INVITE digest according to
  the configured termination authentication. The selector rejects REGISTER
  and requires leading-plus caller ID and provider destination syntax,
  including when selected as failover. This does not validate ownership,
  country allocation, geographic permission or the provider's allowed
  caller ID rules. See the [provider documentation](https://www.twilio.com/docs/sip-trunking).
- **Telnyx:** confirm the SIP connection's assigned registration/IP mode,
  origination and termination settings, authorized caller ID and source
  IPs. FQDN-based delivery, NAT behavior and digest-only authentication
  require separate interoperability evidence. See [connection types](https://support.telnyx.com/en/articles/4245868-sip-connection-types).
- **Generic SIP:** use only a compatible account-approved mode.

A previous stored credential is reused only for an unchanged provider,
authentication mode, server, port and username on the same trunk. Moving
to a different account or mode requires explicitly entering a password.
The API never returns the password.

## Routing and acceptance

Keep existing [exact route and admission safeguards](outbound.md). Confirm
the exact dialed-provider number and authorized caller ID; this selector
does not automatically format destination numbers. Failover stays limited
to unavailable-channel status, not arbitrary call failures, and retains
independent trunk capacity and caller ID policy. Configure provider-side
usage limits independently. International permissions are separately
default-off; emergency calling is not implemented.

Source tests exercise mode validation, rendered endpoint/auth/registration
objects, secret retention/redaction, destination format and failover
validation using fictional hosts only. Successful rendering does not
establish provider interoperability. No carrier connection or paid call
has been performed by these tests.
