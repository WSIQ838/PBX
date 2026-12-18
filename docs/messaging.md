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

Open **Messaging** as an administrator, choose an approved recipient, enter text (up to 480 characters) and optionally choose a preapproved attachment. Preview mode records an attempt; it does not simulate delivery or make a carrier request. Outbound message text is not retained unless the separate history option below is enabled.

## Deferred authorized live testing

Before live use, confirm your Voxtelesys SMS-enabled sender, intended recipient consent, provider credentials and messaging compliance/registration, billing limits and any media requirements directly with Voxtelesys. Use a provider-approved scoped token with minimum necessary access; the messaging API supports bearer API keys or OAuth access tokens. This implementation reads an operator-supplied bearer token from a separately protected file, not automatic OAuth renewal. The file must be readable only by the intended admin container UID and host administrators.

Only when approved, add `compose.messaging-live.yaml` and set `PBX_MESSAGING_TOKEN_FILE` to the separate protected credential file. No direct public API or webhook is needed for the outbound test. The backend sends exactly one HTTPS POST to `smsapi.voxtelesys.net/api/v2/sms`, with the caller-selected allowlisted recipient, fixed sender, optional approved media and attempt ID in the tag. It requires explicit confirmation, uses certificate-verified TLS, does not follow redirects and never retries automatically.

Attempt IDs, dates, recipient, actor, kind, mode, provider ID and reported status are recorded in the attempt ledger, not the text/attachment or credential. Optional text retention uses a separate scoped table. History is limited to the most recent 100 records in the interface; preview retention is capped and older records are pruned on subsequent attempts. A request ID is recorded before the provider request; timeout or restart may leave `unknown` or `submitting`. **Do not retry until the provider verifies the result**, even if the local UI times out. An accepted or queued result is not delivery. Check status manually for an existing provider ID; the retrieved record must match the original sender and recipient. The local database is not authoritative billing history. The portable config archive excludes this metadata; the offline state-volume backup includes it.

Live outbound delivery, actual MMS media retrieval, live inbound/webhook interoperability, contact and consent management, messaging registration/compliance, multi-number assignment, complete attachment retrieval/storage and end-user messaging and automated OAuth remain unverified/open. Do not enable live mode during development or CI. No real message is sent by automated tests.

Official references: [Messaging API](https://developer.voxtelesys.com/apis/message/), [send](https://developer.voxtelesys.com/apis/message/endpoints/send-a-message/), [retrieve](https://developer.voxtelesys.com/apis/message/endpoints/retrieve-a-message/), [authorization](https://developer.voxtelesys.com/apis/authorization/).

## Optional conversation history

Set `PBX_MESSAGING_HISTORY=1` explicitly in the protected environment used
with the messaging overlay. Default is 0; the existing attempt-only behavior
does not retain new outbound text. Recreate the administrator using the same
lab overlays. On Messaging, choose an approved recipient in **Conversation
history** and select **View / refresh**. The authenticated administrator-only
read path merges the last 100 retained outbound attempts for the *current*
sender/peer pair with up to 100 matching inbound messages (if its separate
receiver is available), displayed chronologically. It labels preview, live
attempt status and received records, indicates an unavailable inbox or
older omitted records, and does not fetch anything from the carrier.
There is no user-portal access or automatic send/reply. Old attempts from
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
