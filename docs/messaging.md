# Voxtelesys SMS/MMS — outbound test integration

The independent PBX now provides an administrator-only outbound message lab using the documented Voxtelesys Messaging API v2. Default deployment is disabled. The explicitly selected preview overlay validates recipient, message and media without any provider request. This overlay does not expose an inbound webhook or public listener. An independent optional [inbound test receiver](inbound-messaging.md) is available; it is not enabled by the outbound overlay.

## Preview

Supply these host environment values in a private lab env file:
- `PBX_MESSAGING_SENDER`: one SMS-enabled authorized North American number in +1 E.164 format.
- `PBX_MESSAGING_RECIPIENTS`: comma-separated 1–10 authorized test numbers, also +1 E.164.
- `PBX_MESSAGING_MEDIA`: optional pipe-separated list of at most five preapproved, provider-reachable HTTPS media URLs; do not include private credentials in URLs.
- `PBX_MESSAGING_DAILY_LIMIT`: maximum live attempts in a rolling 24 hours, 1–10 (default 5). Live attempts also require a minimum 60-second gap. These are local test guards, not provider billing limits.

Use the same isolated project and deployment flags; append the optional messaging overlay:

```powershell
docker compose --env-file .env.lab -p pbx-lab -f compose.yaml -f compose.messaging.yaml up -d --build --wait admin
```

Open **Messaging** as an administrator, choose an approved sending number and its approved recipient, enter text (up to 480 characters) and optionally choose a preapproved attachment. Preview mode records an attempt; it does not simulate delivery or make a carrier request. Outbound message text is not retained unless the separate history option below is enabled.

## Additional administrator sending numbers

The base sender remains required for backward compatibility. Optionally set
`PBX_MESSAGING_ADDITIONAL_LINES` to a private JSON object mapping up to four
additional SMS-enabled +1 E.164 numbers to their separate lists of one to ten
authorized correspondents. The following fictional numbers are examples only:

```dotenv
PBX_MESSAGING_SENDER=+12025550102
PBX_MESSAGING_RECIPIENTS=+12025550101
PBX_MESSAGING_ADDITIONAL_LINES='{"+12025550104":["+12025550103"]}'
```

Do not reuse a configured sending number as a correspondent. Recreate the
admin container with the same approved overlays before reading/selecting the
new lines in **Messaging**. Existing administrator clients that omit `sender` still select
the primary sender. Personal clients automatically use their currently assigned line. The server checks the exact selected pair on every send
and conversation read; having permission for a peer on one line does not
authorize that peer on another line. The single rolling live daily limit
and 60-second minimum interval apply across **all** lines, not each number.
Every configured line supports the optional dedicated extension assignment.
While a line is assigned, administrator origination on that line is refused;
unassigned lines remain administrator-only. A user cannot choose another sender.

For multiple receive numbers, use the isolated inbox overlay and configure
`PBX_INBOX_PAIRS` as an exact recipient-to-approved-sender map as described in
[inbound messaging](inbound-messaging.md). The optional inbox is not a public
listener. The sender choice is stored in a separate attempt metadata table
even without message-text retention. Existing rows with recorded sender
in retained text history are migrated without guesswork; legacy rows without
recorded sender show **Unknown (legacy)** and cannot be refreshed from the
provider. Changing the active pair allowlist prevents refresh of old
out-of-scope records. No historical attempt, message body, or assignment is
fabricated. Before rollback, preserve the stopped-state backup and revoke personal assignments
if attempting a version downgrade; use the version-matched offline backup rather
than an older application on the newer volume. The primary legacy grant table
is retained; additional grants are stored separately with account and restore
revocation.

## Deferred authorized live testing

Before live use, confirm your Voxtelesys SMS-enabled sender, intended recipient consent, provider credentials and messaging compliance/registration, billing limits and any media requirements directly with Voxtelesys. Use a provider-approved scoped token with minimum necessary access; the messaging API supports bearer API keys or OAuth access tokens. This implementation reads an operator-supplied bearer token from a separately protected file, not automatic OAuth renewal. The file must be readable only by the intended admin container UID and host administrators.

Only when approved, add `compose.messaging-live.yaml` and set `PBX_MESSAGING_TOKEN_FILE` to the separate protected credential file. No direct public API or webhook is needed for the outbound test. The backend sends exactly one HTTPS POST to `smsapi.voxtelesys.net/api/v2/sms`, with the caller-selected allowlisted recipient, explicitly allowlisted sender/recipient pair, optional approved media and attempt ID in the tag. It requires explicit confirmation, uses certificate-verified TLS, does not follow redirects and never retries automatically.

Attempt IDs, dates, recorded sender, recipient, actor, kind, mode, provider ID and reported status are recorded in the attempt ledger, not the text/attachment or credential. Optional text retention uses a separate scoped table. History is limited to the most recent 100 records in the interface; preview retention is capped and older records are pruned on subsequent attempts. A request ID is recorded before the provider request; timeout or restart may leave `unknown` or `submitting`. **Do not retry until the provider verifies the result**, even if the local UI times out. An accepted or queued result is not delivery. Check status manually for an existing provider ID; the retrieved record must match the original sender and recipient. The local database is not authoritative billing history. The portable config archive excludes this metadata; the offline state-volume backup includes it.

Live outbound delivery, actual MMS media retrieval, live inbound/webhook interoperability, contact and consent management, messaging registration/compliance, complete attachment retrieval/storage, general shared/team inboxes with synchronized carrier history and automated OAuth remain unverified/open. Do not enable live mode during development or CI. No real message is sent by automated tests.

Official references: [Messaging API](https://developer.voxtelesys.com/apis/message/), [send](https://developer.voxtelesys.com/apis/message/endpoints/send-a-message/), [retrieve](https://developer.voxtelesys.com/apis/message/endpoints/retrieve-a-message/), [authorization](https://developer.voxtelesys.com/apis/authorization/).

## Optional conversation history

Set `PBX_MESSAGING_HISTORY=1` explicitly in the protected environment used
with the messaging overlay. Default is 0; the existing attempt-only behavior
does not retain new outbound text. Recreate the administrator using the same
lab overlays. On Messaging, choose an approved sender and peer in **Conversation
history** and select **View / refresh**. The authenticated administrator-only
read path merges the last 100 retained outbound attempts for the *current*
sender/peer pair with up to 100 matching inbound messages (if its separate
receiver is available), displayed chronologically. It labels preview, live
attempt status and received records, indicates an unavailable inbox or
older omitted records, and does not fetch anything from the carrier.
This administrator conversation API has no user-portal access or automatic send/reply; the separately scoped personal portal is described below. Old attempts from
before opt-in cannot be reconstructed. Changing an approved peer/sender
prevents reading its old history through the current-scope view.

New outbound bodies (including preview and ambiguous attempts) are stored in
the protected SQLite state, with no attachment URL, credential or provider ID
in the conversation response. The local outbound text cap is 1,000 records
and 30 days, with prune on startup, send, read and an hourly enabled-service
maintenance pass. Existing preview-ledger bounds can shorten retention.
Inbound retention remains independent. Text is **not encrypted at rest**;
review consent, local access, deletion and backups before enabling. Turning
history off stops new retention and disables the conversation API; it does
not irreversibly delete old records. Retention cleanup runs while history is
enabled; disabling/stopping it can leave prior records on disk, and backups
may contain copies. Review the state/volume retention policy before disposal.
The portable configuration archive excludes message content; offline full
volume archives can contain it. This is a bounded lab conversation view,
not a complete synchronized carrier record or attachment archive.

## Optional dedicated extension messaging lines

Each separately configured Voxtelesys test line can have **one dedicated
user account and extension**, up to five lines in the current deployment. Each
account and extension can have at most one assignment. Unassigned numbers
remain administrator-only. The assigned user can send SMS or an MMS with one
operator-approved media URL, and read new inbound messages for the approved
number pairs. The existing preview/live mode, fixed carrier destination,
credential mount, daily attempt limit and live minimum interval are unchanged.
Preview mode never contacts the provider.

For a disposable HTTPS lab, combine the existing private TLS deployment,
messaging and isolated inbox overlays:

- `compose.yaml`, `compose.secure.yaml`, `compose.messaging.yaml`,
  `compose.inbox.yaml`
- Set `PBX_PERSONAL_MESSAGING=1` and `PBX_MESSAGING_HISTORY=1`, use dedicated
  approved test senders and correspondents, and configure the matching inbound
  test recipient and sender lists and exact `PBX_INBOX_PAIRS` for multiple numbers. Use preview mode first; do not add the live
  overlay unless authorized to incur provider charges. Do not use a shared
  customer messaging DID. Any approved media URL must be safe for the assigned
  user and carrier to see; do not include private credential-bearing links.
- Use a certificate-verified HTTPS connection. No HTTP personal messaging
  is offered, and the isolated inbox gateway still has no admin/database access.
- In **Messaging → Dedicated user messaging lines**, select the approved sending
  number, then explicitly assign one enabled named user and its current extension. The assignment is bound to
  the current deployment's exact sender, peer/media allowlist, mode and limit.
  Revoke the previous assignment of the selected line or account before reassigning it. Other line assignments remain independent. An existing
  unresolved submitting attempt prevents an assignment: reconcile provider
  status rather than replaying or manually editing the database.
- The user opens **SMS / MMS**, selects an approved correspondent, and
  explicitly confirms each submission. Incoming and outbound retained
  text refresh while the page is active. No automatic background delivery,
  retries, address-book dialing authority, or remote attachment downloads.
  Incoming MMS shows attachment counts only. The user does not get the
  provider credential, provider message identifier, admin inbox or other peers'
  conversation data. The administrator may still inspect the authorized
  existing lab history and refresh status with the provider, but cannot
  originate from the dedicated line until the assignment is revoked.

The user sees only their current grant's own outbound attempts and exact-pair
inbound callbacks whose provider receipt timestamp **and** local insertion
time meet the next-second assignment boundary. Older retained messages and
delayed old callbacks are excluded. A new callback after assignment might
still be a reply to an earlier external conversation; PBX cannot determine
carrier-side thread ownership, so dedicate the DID and approved contacts to
that user and review any reassignment deliberately.

Revocation, account disable/reassignment/deletion, password changes, MFA
reset and OIDC binding changes invalidate the grant and its user-visible
ownership records. Changing a line’s messaging policy or removing its number revokes that line grant.
Turning off personal messaging, or restoring portable configuration or full
volumes, revokes every grant.
This is not a deletion of retained administrator lab history or provider
records. A submission committed just before revocation can already be
in flight; revocation cannot cancel a carrier request.

Only the current named account and session can read or reserve an attempt.
Preview also has a ten-attempt-per-minute grant limit. Live sends are subject
to the existing shared rolling-24-hour limit and minimum 60-second interval,
including attempts from prior assignments. The body is excluded from audit
entries; it remains in opt-in bounded administrator message history. Operator
policy, consent, retention, carrier messaging registration and real live
Voxtelesys interoperability still require separate acceptance.

The separate inbox CI fixture now tests certificate-verified HTTPS assignment,
exact account authorization, old-history exclusion, a new synthetic callback,
explicit preview-only sending, and revocation; a native Chrome UI fixture
tests actual portal rendering and page cleanup without any provider calls.
[Certificate-verified HTTPS and native Chrome UI scenario passed](https://github.com/WSIQ838/PBX/actions/runs/50684901254/job/156398634878), including page cleanup; 222 local Python tests passed. This is not live carrier acceptance.

## Optional final-delivery receipt observations

A separately authenticated optional receiver can correlate terminal per-recipient
callbacks with already recorded live attempts. Both the administrator and the
current authorized personal line owner can see advisory status (or conflict).
Preview attempts never match; the original provider status and ledger are not
changed. See [delivery receipt configuration and acceptance limits](delivery-receipts.md).
