# Optional Voxtelesys final-delivery receipts

This development feature consumes **separately authenticated final receipt observations**. It does not replace the existing authenticated provider status lookup, prove that a handset received a message, or enable live messaging. The synthetic Docker lab keeps the administrator in preview mode and sends only local test notifications.

## Local configuration

Use the base and messaging overlays, plus `compose.delivery-receipts.yaml` (and the inbox/secure overlays if using dedicated user messaging). Choose explicit test recipients already authorized on the messaging lines:

- `PBX_DLR_RECIPIENTS`: comma-separated unique canonical NANP numbers (up to 50).
- `PBX_DLR_TOKEN_FILE`: independent host file with a randomly generated 64-character lowercase hexadecimal token, readable by the container's PBX UID. Protect the host file from other users.
- `PBX_DLR_PORT`: optional loopback port, default 8092.
- `PBX_DLR_CALLBACK_URL`: omit in preview. For an independently approved live messaging test only, an exact HTTPS DNS hostname with path `/webhooks/voxtelesys/dlr`, no credentials, query, fragment or custom port. The outbound request adds this URL with POST as the status callback, but the URL cannot configure or authenticate the carrier webhook by itself.

The receiver publishes only on IPv4 loopback and joins its own Docker network. It has no core state, generated configuration, inbox or messaging-provider credential mounted. The admin has a read-only mount of its separate observation volume and no receiver token. The gateway only accepts the specific POST route with an exact bearer header and JSON; its health endpoint does not disclose records. Do not expose the admin interface or proxy arbitrary paths.

The documented Voxtelesys [delivery receipt contract](https://developer.voxtelesys.com/apis/message/webhooks/dlr/) should be checked against the actual account's per-recipient callback shape, authorization/header support, provider message ID mapping and retry behavior before any real use. If the provider cannot authenticate this callback directly, leave this feature private; any authenticated ingress bridge requires its own design and acceptance. Do not place the token in a callback URL or log it. Public TLS, ingress rate limits, authorization and test-recipient consent remain external requirements.

## Matching, visibility and retention

The receiver accepts a bounded JSON document containing exactly the documented per-recipient type, batch/message identifiers, the locally generated message tag, one recipient number, timezone-aware event time, a terminal status (delivered, failed, unknown or expired), and bounded error object. Unapproved recipients and stale receipts are discarded; malformed/multi-recipient/batch-only or ambiguous records are rejected. Batch IDs, message text, error descriptions, attachment URLs, headers and raw payloads are not retained.

The core matches only existing live attempts with the same locally generated request tag, exact recorded provider message ID, date plausibility, recipient and currently approved originating line. A provider returning only a batch ID does not establish that match. Preview attempts never match. Repeated identical observations are idempotent, and differing final statuses show **conflict** rather than choosing a winner. The original attempt ledger is not modified and the provider-status lookup is still the independent verification step. The administrator sees the advisory observation alongside the attempt; the personal thread shows only matches on the current grant's already-visible outgoing messages, never a provider ID or raw record. Revoking or reassigning the line does not convey prior grant history.

The independent SQLite volume retains up to 2,000 observations for seven days, pruned on ingestion and hourly while running. The admin fails closed to an unavailable observation source if it cannot read the bounded local data. This transient ancillary volume is intentionally outside the existing exact seven-volume recovery contract; the base installer/upgrade tooling does not support this overlay's additional resource set. It is not backed up or restored by the standard full-volume or portable configuration procedures. Loss of observations is possible; do not rely on them for delivery proof or audit retention. Treat the normalized recipient numbers/IDs as sensitive data.

## Acceptance status

Five synthetic source cases cover authentication, exact schema, deduplication, retention, callback configuration, admin lookup, grant isolation/revocation and conflicts. The isolated native Compose fixture exercises the actual image, loopback route, read-only mount and unchanged preview-runtime ledger. Neither fixture contacts the provider. Live Voxtelesys SMS/MMS, public gateway authorization, physical phones, Windows Docker networking and disaster recovery of additional overlays remain unverified.
