# Bulk extension onboarding and migration preparation

This is a vendor-neutral CSV importer for **new internal phone extensions**. It does not read another PBX or attempt to extract its authentication secrets. It is not a complete 3CX or FreePBX migration tool.

## Prepare a phone list

Save a UTF-8 CSV (optional UTF-8 BOM, at most 16,000 characters) with the exact header and two columns:

```csv
extension,name
103,Reception
104,Office
105,Conference Desk
```

Use a unique valid three- or four-digit phone extension and a display name of 1–60 characters using the existing permitted characters. Do not include SIP passwords, user login passwords, trunk information, DIDs or other data. If you export a phone list from another system, extract only the approved extension and name columns into this format. No vendor-specific export format compatibility is claimed.

## Import as a draft

1. In the local administrator console, open **Extensions → Bulk extension onboarding**.
2. Choose or paste the CSV, then click **Preview import**. The server validates the format, names and phone numbers against the complete saved configuration. Duplicate, existing, reserved emergency, occupied service and active parking-slot numbers are rejected. The PBX supports a maximum of 100 phone extensions in this build.
3. Review the exact list and select **Create extensions**. The server rechecks the revision and collision constraints and commits all new extensions in one SQLite transaction. Concurrent changes require a new preview. A failed import saves nothing. No existing phone password or settings are overwritten.
4. Each new SIP password is independently generated on the server. The initiating admin receives it only in the immediate result, masked by default. Reveal or explicitly download the one-time credential CSV and store it in an approved password manager or protected local storage. The panel clears after 90 seconds or leaving the page. The downloaded CSV is **plaintext** and is not an encrypted backup; handle and remove unneeded copies securely. If the result is lost, use administrator credential rotation on each imported extension; do not try to import an existing extension again.
5. The saved draft is not the running engine. Review configuration, optionally add a user account for each needed phone, generate a snapshot and apply it deliberately in an approved maintenance window. Do not configure or activate operational carrier routes yet.

The audit entry records actor, revision and count only, never the generated SIP passwords. The state API remains redacted. The previous draft is available for one-step rollback according to the existing rollback rules. Restoring a draft is not an automatic engine rollback.

## Migration acceptance (deferred)

First export backups from the old PBX and retain its settings separately. Do not disconnect the existing operational PBX merely to import names into this development instance. Inventory vendor-specific trunks, DIDs, business hours, prompts, groups, queues, voicemail, recording requirements, account mappings, phone models, secure network and emergency-calling requirements separately. Create a planned isolated configuration, verify every reference, register test phones and test calls, and agree on a maintenance and rollback plan before switching provider routes. Physical phone registration, carrier migration and Windows deployment have not been tested by this implementation.
