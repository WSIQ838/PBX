# Inbound Voxtelesys SMS/MMS lab

The optional MO (message origination) receiver accepts the documented Voxtelesys JSON callback schema. The gateway has a separate non-root container, network, loopback port, random bearer credential and inbox volume. It has no admin token, generated configuration, state volume or outbound provider credential. The admin reads the inbox through a read-only mount and its existing admin-only API; operations-monitor and extension accounts cannot read it.

No provider traffic is enabled by default. In a separate development project, configure the following private lab settings, using only authorized real numbers at the later approved acceptance stage:

- `PBX_INBOX_RECIPIENTS`: comma-separated one to ten SMS-enabled North American test recipients.
- `PBX_INBOX_SENDERS`: comma-separated one to twenty separately authorized test senders.
- `PBX_INBOX_TOKEN_FILE`: independent randomly generated 64-character lowercase hexadecimal token in a protected file readable by UID 10001. Do not use the admin or provider API token.
- `PBX_INBOX_PORT`: optional local TCP port (default 8091).

```powershell
docker compose --env-file .env.lab -p pbx-lab -f compose.yaml -f compose.inbox.yaml up -d --build --wait admin inbox
```

The local receiver accepts only POST `/webhooks/voxtelesys/mo`, JSON and the valid independent bearer credential. Requests are capped to 16 KiB, text to 2,000 characters, media count to ten and concurrent requests to 20. It accepts timezone-aware timestamps within the appropriate retention window, normalizes +1/1 phone numbers and discards authenticated events outside the test allowlists or time window. Duplicate canonical payloads are deduplicated: the documented callback has no provider message ID, so payload-equivalent distinct events may also be deduplicated. It persists text plus media count, but never stores attachment URLs, retrieves attachments, follows links or sends replies. Message bodies are rendered as text.

In **Messaging**, administrators can filter the separate inbound table by sender or recipient and page through older entries. Read access is audited without message text. Retention is 30 days and 5,000 messages, whichever comes first; pruning runs upon ingest, startup and hourly while the receiver is active. The database is plaintext in a protected volume; use host disk encryption and an approved data-handling policy. The optional `inbound-messages` volume is **not** included in the existing seven-volume offline recovery helper or portable configuration archive; preserve separately with an approved encrypted offline backup method if required. Do not rely on SQLite secure deletion for erasure of backups, host snapshots or raw storage.

## Deferred provider acceptance

The provider requires a publicly trusted TLS certificate for its callback. Do not publish the PBX admin console or gateway's raw HTTP port. After explicit approval, use an independently secured and monitored HTTPS reverse proxy/edge on a dedicated hostname exposing only this exact POST route, forwarding the Authorization header to the loopback gateway. Enforce request size, timeout, connection and rate limits there and disable request-body/credential logging. Configure the provider callback's bearer token authentication only after verifying the endpoint and authorized recipients. The prototype does not provision the reverse proxy, issue certificates, change router/firewall rules, automatically configure a provider account or assume provider webhook IP ranges. Public ingress/security review and real delivery are still outstanding.

Source tests and the disposable Docker workflow use synthetic JSON over loopback; no actual carrier or public delivery is attempted. Check provider compatibility with the strict documented MO fields and timestamp representation before live use. MMS retrieval, extension-level assignment and unified conversation/reply history are not implemented.

Reference: [Voxtelesys MO schema](https://developer.voxtelesys.com/apis/message/webhooks/mo/) and [webhook token authentication](https://developer.voxtelesys.com/apis/webhooks/).

## Optional exact multi-number ingress policy

The legacy inbound recipient and sender lists are still required. For multiple
receive numbers, additionally set `PBX_INBOX_PAIRS` to a JSON map of each
canonical +1 E.164 recipient to its own list of authorized sending numbers.
The map's recipient keys and union of sending numbers must exactly equal
the two configured lists. Example fictional lab numbers:

```dotenv
PBX_INBOX_RECIPIENTS=+12025550102,+12025550104
PBX_INBOX_SENDERS=+12025550101,+12025550103
PBX_INBOX_PAIRS='{"+12025550102":["+12025550101"],"+12025550104":["+12025550103"]}'
```

In this example a message from the second sender to the first recipient is
discarded even though both numbers appear in the respective lists. Omit
the optional map to retain legacy list behavior. Use exact pairs for
multi-number deployments. The policy only controls new ingress; no historical
administrator inbox entries are silently deleted by a policy change. The
administrator conversation API independently requires the current outgoing
line/peer pair. Attachment URLs are never retained or fetched; the gateway
remains isolated and loopback-bound.

Final outbound delivery receipts are a different event type and endpoint. See
[the separate delivery-receipt gateway](delivery-receipts.md); do not route DLR
payloads to the MO receiver or reuse its token.
