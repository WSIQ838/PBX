# Importing an approved company-directory snapshot

The company phone directory supports manual CSV exchange with CRM, contact management and other address book software. Manual CSV import needs no network access or provider credentials. Optional [HubSpot batch-read](hubspot-directory.md) and [Microsoft 365 contact](microsoft-directory.md) connectors prepare approved CSV snapshots outside PBX. The reviewed synchronization utility can preview and explicitly apply a matching snapshot via loopback HTTPS; it never deletes or applies unattended.

## Prepare and preview

1. Export only organization-wide approved business contact names and international numbers. Do not export confidential customer or employee details.
2. Save a UTF-8 CSV with exactly two columns in this order, including the header:

   ```csv
   name,number
   Reception,+12025550101
   "Service, West",+12025550102
   ```

   Each name is printable and at most 60 characters, each number starts with + and contains 7–15 digits beginning with a nonzero digit, and each number must be unique in the file. Maximum: 500 rows and 64 KiB. Quote commas as appropriate. Extra columns, multiline names, malformed CSV and duplicate numbers are rejected as a whole.
3. Sign in as a PBX administrator and open **Company phone directory**. Choose a CSV file or paste the contents.
4. Keep **Add only** to alert on an existing number with a different name, or explicitly choose **Allow approved name updates** to rename existing entries without changing their ID.
5. Preview. Review every proposed new contact, rename, unchanged entry and conflict. An over-capacity or conflicting plan cannot be applied; resolve it and preview again.
6. Select **Apply approved import** and confirm. The PBX rechecks the current directory and the exact normalized import under a single database transaction. If any existing row was modified or the import changed since preview, re-preview. Unrelated rows are preserved, and existing contact versions advance only on actual name changes.

There are no deletions, no calls, no messages, and no changes to SIP credentials, routing, outbound permissions or configuration revision. The audit records only the operator and counts. The imported directory is visible to assigned extension users and is covered by the existing encrypted portable backup. Keep the original file private and remove it when no longer required.

## API

- POST `/api/shared-contacts/import/preview`: JSON `csv_text`, optional `mode` (`add-only` or `update-names`).
- POST `/api/shared-contacts/import/apply`: same input plus the preview's `digest`.
- Preview returns a row-by-row proposed plan, counts, capacity flag and can_apply. Apply returns the new directory and counts.
- Administrator authorization is required for both. Stale previews return 409; malformed, conflicting, over-capacity or unchanged imports return 422.
- The SHA-256 preview digest is an optimistic concurrency check, not a bearer credential; both calls require administrator authorization.

Synthetic API tests cover access control, malformed or oversized CSV, conflicts, stale/tampered previews, capacity, audit privacy, preservation of unrelated contacts and no change to outbound permissions.
