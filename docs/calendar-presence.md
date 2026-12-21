# Optional private calendar availability connector

This integration shares **only current busy/free availability** with named
internal directory users. It is separate from saved conference admission,
manually declared availability and observed SIP phone state. It never changes
DND, forwarding, queue membership, call authorization, conference bookings or
any external calendar. It does not publish calendar event titles, participant
identities, account identifiers, meeting links or time windows to PBX.

## Enable and consent

1. Keep the default loopback administrator binding. Use the existing private
   HTTPS deployment instructions and trusted administrator certificate:
   [secure deployment](secure-deployment.md). The base plaintext deployment
   refuses this option.
2. In the approved isolated HTTPS deployment's protected environment file,
   set `PBX_CALENDAR_PRESENCE=1`. Recreate the admin service with the exact
   existing Compose overlays and project. The feature is off by default;
   switching it off and restarting revokes all connector grants and signals.
   No public webhook or new listening port is configured.
3. From a named **assigned extension** account, enable saved directory presence
   sharing in My extension and save. In **Calendar availability connector**,
   read the consent statement, check the confirmation and create the connector
   token. Copy the one-time `pbxcal_…` value directly to the authorized
   connector's protected secret storage. It is not a web session, SIP password
   or administration credential. Never paste it into logs, source control,
   public automations or a URL. The display clears on navigation, hiding the
   tab or after two minutes.
4. The connector token is valid for seven days at most, bound to this user,
   extension, current saved revision and applicable MFA policy. Rotation
   clears the old token and signal. Any saved PBX configuration revision change,
   account reassignment, credential or MFA identity change, OIDC binding change,
   explicit revocation or restore removes the grant. The stored secret is a
   one-way digest; grants and signals are not portable configuration and are
   removed even from a restored full-volume archive. Reauthorize intentionally
   after any such event.

## Write-only integration contract

For an independently managed calendar automation running on the authorized
host, publish the following JSON to
`POST https://127.0.0.1:8445/api/calendar-presence` using its own verified
administrator TLS trust and an Authorization bearer header containing
the scoped token. Substitute your actual selected local HTTPS port.

```json
{"status":"busy","ttl_seconds":120}
```

Only `busy`, `free`, or `clear` is allowed, with TTL 60–900 seconds
(`clear` immediately removes the signal). Unknown properties and invalid
types are rejected. The token can only publish the originating user's status;
it cannot read the directory, messages, settings, credentials, calendar
details or control the PBX. An accepted request returns
`{"accepted":true}`. Repeated submissions under 15 seconds are refused.
A status automatically expires; an unavailable calendar must be reported as
`clear`, never assumed free. The directory refreshes while visible, roughly
every 15 seconds, and clears on missing data, navigation or hidden tab. An
unknown/expired value is not an availability guarantee.

## Google Calendar FreeBusy reference connector

The one-shot Python 3.12+ helper `tools/calendar_presence_connector.py` is
run **outside** the PBX container under a separately approved scheduler or
manually. It calls the [Google Calendar FreeBusy API](https://developers.google.com/workspace/calendar/api/v3/reference/freebusy/query)
for only the approved account's primary calendar and a narrow current UTC
interval. It requires a current **delegated** Google OAuth access token issued
by the operator's own approved OAuth flow with a minimal free/busy scope such
as `https://www.googleapis.com/auth/calendar.freebusy`. It does not automate
OAuth consent, refresh credentials, request full calendar contents, store
provider credentials in PBX or call a calendar write API. Use the authorized
connector's existing credential refresh process to maintain the access-token
file. Keep that file and the PBX token file in a protected local directory with
ACLs limited to the scheduler identity, containing exactly one secret each.
The PBX CA file must be the intended trusted administrator certificate or CA.

Example (PowerShell from the checked-out PBX repository):

```powershell
python .\tools\calendar_presence_connector.py `
    --google-access-token-file C:\ProtectedSecrets\google-access-token.txt `
    --pbx-token-file C:\ProtectedSecrets\pbx-calendar-token.txt `
    --pbx-ca-file C:\PBX\tls\admin.crt `
    --pbx-origin https://127.0.0.1:8445
```

The helper uses certificate-verified HTTPS, a fixed Google endpoint and
exact loopback PBX destination, bounded responses, a finite timeout and no
redirects or environment proxies. It discards the provider calendar identity
and all busy interval data after classification. Only `busy` or `free` for
the current instant with a 120-second TTL is sent to the PBX. If the provider
request or its response fails, it attempts `clear`; it never assumes free.
The result is a small JSON object with no secrets or event details:
exit 0 published; 1 invalid local configuration; 2 provider unavailable and
signal cleared; 3 PBX publication failed (previous signal expires normally).

Schedule no more often than once per minute, without overlapping runs.
Configure bounded execution and independent alerting for failure. The
integration does not install a task or change a firewall; it is not a
production OAuth client or a fully synchronized calendar. Google and PBX
provider-network requests have **not** been made by source tests; the adapter
contract is tested with injected mock responses. The native HTTPS browser CI
uses synthetic credentials against the disposable local PBX only. Real Google
authorization, provider behavior, scheduler and production deployment
require later approval and validation.
