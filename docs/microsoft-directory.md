# Microsoft 365 contacts and reviewed directory synchronization

This optional operator-run connector reads a small, explicitly approved selection
of contacts through Microsoft Graph into a protected UTF-8 company-directory CSV.
It is separate from calendar presence. It can use an existing delegated Graph
access token, but it does not acquire credentials, automate consent, enumerate
mailboxes or contacts, or write to Microsoft 365.

## Setup and snapshot

Use the global Microsoft Graph v1.0 endpoint with the least-privilege delegated
permissions needed for [get contact](https://learn.microsoft.com/en-us/graph/api/contact-get?view=graph-rest-1.0)
and [get signed-in user](https://learn.microsoft.com/en-us/graph/api/user-get?view=graph-rest-1.0)
(`Contacts.Read` and `User.Read`). Arrange a valid access token externally;
do not use an application-only or broad directory token. Confirm that sharing
these names and numbers with all assigned company-directory users is appropriate.

Create a private directory outside the source checkout. On POSIX use mode 0700
and owner-only files (0600); on Windows configure restricted ACLs and inheritance
before writing credentials or contacts. Save a token file and an approval JSON
file of this structure using independently approved actual Graph immutable IDs:

```json
{
  "account_id": "12345678-1234-1234-1234-123456789abc",
  "contacts": [
    {"id": "ExampleImmutableId123", "phone": "business"},
    {"id": "AnotherImmutableId456", "phone": "mobile"}
  ]
}
```

The account ID is the explicitly approved signed-in user's Graph object ID; it
is read before and after the contact snapshot. The contact IDs must use the
[immutable ID format](https://learn.microsoft.com/en-us/graph/outlook-immutable-id)
and match the returned object IDs exactly. The connector does not discover or
infer them. Supply 1–25 unique IDs and choose either one business phone or the
mobile phone per contact. If the chosen business phone array contains zero or
multiple numbers, the mobile phone is missing, a number is ambiguous/non-E.164,
an ID is absent, the account changes, or any read fails, the entire snapshot is
refused; no partial CSV is published. No private notes, email addresses, contact
IDs or raw provider response are retained in the snapshot.

Example (replace paths with your protected files):

```powershell
python tools/microsoft_directory_connector.py --graph-access-token-file C:\PrivatePBX\graph-token.txt --approval-file C:\PrivatePBX\approved-contacts.json --output C:\PrivatePBX\directory-2026-12-22.csv
```

This command makes only fixed-host TLS GET requests, refuses redirects and
environment proxies, checks account and exact contact identity, uses a bounded
snapshot deadline, and writes an exclusive new file. The token must remain valid
throughout the bounded operation. No provider request is attempted in tests.

## Review and apply the snapshot

Use the existing [directory import UI](directory-import.md), or use the separate
`tools/directory_sync.py` utility with the same Microsoft, HubSpot or manual
CSV. The utility requires the PBX's certificate-verified **loopback HTTPS** admin
endpoint, exact trusted CA, an independently authorized administrator session
token file (recommended) or the 64-hex recovery token, and an owner-only source
CSV. The PBX token is never sent to Microsoft or HubSpot.

1. Create a new review file; this submits only a read-only preview and records
   the exact CSV byte hash, normalization policy, origin, proposed changes and
   current-directory-bound digest.

   ```powershell
   python tools/directory_sync.py --pbx-ca-file C:\PrivatePBX\admin-ca.crt --pbx-token-file C:\PrivatePBX\admin-token.txt --csv C:\PrivatePBX\directory-2026-12-22.csv --mode add-only --preview-output C:\PrivatePBX\directory-review.json
   ```

2. Open the private review JSON and inspect each row, the counts and
   `can_apply`. Use `update-names` instead only if existing matching
   numbers' new names are explicitly approved. Review files contain personal
   data; protect them and remove when no longer needed.

3. After reviewing, supply the exact plan digest from that file:

   ```powershell
   python tools/directory_sync.py --pbx-ca-file C:\PrivatePBX\admin-ca.crt --pbx-token-file C:\PrivatePBX\admin-token.txt --csv C:\PrivatePBX\directory-2026-12-22.csv --apply-plan C:\PrivatePBX\directory-review.json --confirm-digest REVIEWED_64_HEX_DIGEST
   ```

The apply command verifies the CSV byte hash, origin, exact confirmation and
current provider-independent PBX preview, then asks the server to apply the
same digest transactionally. The server refuses stale or conflicting plans.
There are no deletions and no automatic write/retry or provider contact changes.
A changed source phone number is a proposed new entry; handle retirement of
the old entry separately through administrator review. If the apply response
is not confirmed, inspect the current directory before attempting a new plan.

The two tools implement a repeatable **reviewed** snapshot synchronization
path, not unattended continuous bidirectional synchronization. Real delegated
consent, actual Graph contact ID/phone representation, provider availability,
trusted Windows certificates and production data sharing remain to be
independently validated. Four synthetic Graph cases and four synthetic PBX
API synchronization cases cover exact identity, bounded failures, strict
CSV matching, stale/changed plans, role-authenticated transactions and name
updates. No external provider requests or real directory writes were performed.
