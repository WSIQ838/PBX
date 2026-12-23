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

The Python 3.12+ helper `tools/calendar_presence_connector.py` is
run **outside** the PBX container under a separately approved scheduler or
manually. It calls the [Google Calendar FreeBusy API](https://developers.google.com/workspace/calendar/api/v3/reference/freebusy/query)
for only the approved account's primary calendar and a narrow current UTC
interval. It requires an operator-approved **delegated** Google OAuth grant
with the minimal free/busy scope `https://www.googleapis.com/auth/calendar.freebusy`.
It does not automate OAuth consent, request full calendar contents, store
provider credentials in PBX or call a calendar write API. For the original
manual access-token mode, use the authorized connector's existing credential
refresh process to maintain the access-token file. Keep that file and the PBX token file in a protected local directory with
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

### Optional bounded automatic OAuth refresh

If your separately approved Google OAuth client has already received a delegated
offline refresh token using **only** the Calendar FreeBusy scope, create a local
JSON file with exactly these properties (placeholders shown, not usable secrets).
Follow Google's [offline access documentation](https://developers.google.com/identity/protocols/oauth2/web-server#offline)
and [Calendar API scope guide](https://developers.google.com/workspace/calendar/api/auth).

```json
{
  "client_id": "YOUR_APPROVED_CLIENT_ID.apps.googleusercontent.com",
  "client_secret": "YOUR_APPROVED_CLIENT_SECRET",
  "refresh_token": "YOUR_APPROVED_DELEGATED_REFRESH_TOKEN",
  "scope": "https://www.googleapis.com/auth/calendar.freebusy"
}
```

Keep this file outside the checkout, restrict its owner, directory and ACLs
to the dedicated connector identity (POSIX mode 0600; explicitly configure
and verify Windows ACLs). Do not share it, put it in the PBX backup, or include
its contents in commands or task logs.

```powershell
python .\tools\calendar_presence_connector.py `
    --google-refresh-config-file C:\ProtectedSecrets\google-refresh.json `
    --pbx-token-file C:\ProtectedSecrets\pbx-calendar-token.txt `
    --pbx-ca-file C:\PBX\tls\admin.crt `
    --pbx-origin https://127.0.0.1:8445 `
    --poll-count 59
```

The fixed certificate-verified Google token endpoint is the only destination
for refresh credentials. It must return a bearer access token with the
**exact** granted free/busy scope and a bounded lifetime (120–7200 seconds).
Missing or broader returned scope, unexpected credential rotation and
malformed grants are refused. No new refresh tokens are accepted. Access tokens
are reused in process memory until close to expiration, using a monotonic
clock; nothing is cached on disk or written to PBX. The optional polling count
is 1–120; it sleeps 60 seconds between completed polls and stops after the
specified number, or immediately after a provider failure (attempts clear)
or PBX refusal. No background service, system task or consent flow is
installed. Stop the job and revoke the Google grant and PBX capability if
credentials are removed or compromised. Changing the file alone does not
interrupt an already-running invocation.

Schedule no more often than once per minute in one-shot mode; for bounded
polling, configure the scheduler to prevent overlapping invocations and allow
enough time for all polls and network timeouts. Configure bounded execution
and independent alerting for failure. The integration does not install a task
or change a firewall; it is not a fully synchronized calendar. Google and PBX
provider-network requests have **not** been made by source tests; the adapter
contract, token refresh/reuse and refusal behavior are tested with injected
mock responses. The native HTTPS browser CI uses synthetic credentials against
the disposable local PBX only. Real Google authorization, provider behavior
(including the returned scope and expiry contract), scheduler and production
deployment require later approval and validation.

## Microsoft 365 / Exchange Online reference connector

The separate Microsoft connector uses only Microsoft's documented Graph v1.0
[`/me/calendar/getSchedule`](https://learn.microsoft.com/en-us/graph/api/calendar-getschedule?view=graph-rest-1.0)
endpoint, with a single operator-approved mailbox and delegated work/school
`Calendars.ReadBasic` access. Obtain and refresh that access token through
your organization's approved OAuth process outside PBX. No personal Microsoft
accounts, application-wide access, consent automation, or automatic token
acquisition are provided. The operator must independently confirm consent
scope and mailbox ownership; the tool does not inspect or certify token claims.

Store the mailbox address (one SMTP address), Graph token and independently
issued PBX calendar capability in separate protected files outside the
checkout. Use owner-only POSIX permissions and explicitly verify Windows
ACLs. Use the trusted PBX HTTPS certificate/CA, not a certificate bypass.

```powershell
python .\tools\microsoft_calendar_connector.py `
    --graph-access-token-file C:\ProtectedSecrets\graph-token.txt `
    --mailbox-file C:\ProtectedSecrets\mailbox.txt `
    --pbx-token-file C:\ProtectedSecrets\pbx-calendar-token.txt `
    --pbx-ca-file C:\PBX\tls\admin.crt `
    --pbx-origin https://127.0.0.1:8445 `
    --poll-count 59
```

The connector asks for exactly one five-minute availability slot starting at
the observation time. Microsoft's
[scheduleInformation contract](https://learn.microsoft.com/en-us/graph/api/resources/scheduleinformation?view=graph-rest-1.0)
defines zero as free/working elsewhere; tentative, busy and out-of-office
are conservatively published as busy. This is a bounded look-ahead signal,
not exact current meeting status, presence, call-routing availability or
calendar synchronization of event contents. Responses may contain schedule
item details; these are ignored in memory and never forwarded or logged.
Any missing, mismatched, paginated, errored, unknown or stale response
causes an attempt to clear PBX presence. The independently authorized PBX
signal expires after at most 120 seconds or sooner if its grant expires.

The optional run is bounded to 1–120 polls at 60-second intervals, reading
the externally refreshed protected token file on every poll, stopping on
provider/PBX failure or credential loss. The connector uses certificate
verification, fixed Graph and loopback PBX endpoints, bounded responses,
no redirects or environment proxy. Mock checks cover scope, coarse
classification, metadata isolation, token rotation, stale response and
clear-on-error. Actual Microsoft 365 consent, token issuer/scope,
scheduler operation and provider interoperability still require approved
live-account acceptance.
