# Optional HubSpot directory snapshot connector

This operator-run, read-only reference connector adds a vendor-specific way to
prepare approved business contacts for the PBX company directory. It is not
continuous CRM synchronization, call logging, a CRM write integration, a
webhook, or a reason to expose the PBX administrator endpoint publicly.

## Prerequisites and scope

- Python 3.12+ on the authorized operator workstation.
- Independently approved HubSpot OAuth access token or private app token with
  only the contact-read permission needed for this operation
  (`crm.objects.contacts.read`). Keep the credential outside the PBX repository
  and containers. This helper does not obtain or refresh credentials.
- Explicit approval to share every selected contact with all assigned PBX
  extension users. Do not select private, personal or confidential customers.
  Prepare a text file containing **one numeric HubSpot record ID per line**,
  between 1 and 100 distinct IDs. The helper does not enumerate the database.
- A protected output directory with ACLs restricted to the authorized operator.
  Keep the token file and approved-ID file private as well.

The [HubSpot contacts batch-read endpoint](https://developers.hubspot.com/docs/api-reference/legacy/crm/objects/contacts/batch/get-contacts)
is called once using those exact record IDs and only the first name, last name,
and phone properties. Certificate validation is enabled, with a fixed HTTPS
destination, no environment proxy, no redirect, bounded response and timeout.
The connector rejects an incomplete, missing, extra, duplicated, archived or
invalid result rather than silently exporting partial data. Names must fit the
PBX directory format; ambiguous numbers are refused, not guessed or converted.
Provider responses with names that could be interpreted as spreadsheet
formulas are refused. Only exact international +7–15-digit numbers are accepted.
Provider record IDs, email, associations and other fields are not written.

## Create the snapshot

PowerShell, from the checked-out PBX repository:

```powershell
python .\tools\hubspot_directory_connector.py --access-token-file C:\ProtectedSecrets\hubspot-token.txt --approved-ids-file C:\ProtectedSecrets\approved-contact-ids.txt --output C:\ProtectedSecrets\company-directory.csv
```

Supply a new filename; existing files are never overwritten. A successful
command reports the row count, without customer information or credentials;
failure reports only a generic error and does not intentionally create an
incomplete snapshot. Protect the output on Windows through inherited private
directory ACLs; on POSIX the file is created with mode 0600. Review the CSV
as text in a trusted editor, not an automatically executing spreadsheet.

## Review and apply

Open the PBX administrator's **Company phone directory** and choose the
generated CSV. Use the existing [preview and apply workflow](directory-import.md).
The connector never sends the file to the PBX or modifies it remotely, and
will never start a call or send a message. Keep **Add only** unless a directory
rename has also been approved. The administrator must review every row,
conflict and proposed name change before applying the exact preview.

Repeat with a new file and a newly reviewed set of IDs when needed. No provider
identity mapping or automatic deletion is performed; changing a number creates
a different proposed entry and does not remove the old number. Reconcile
obsolete entries explicitly through the directory editor. Delete temporary
snapshots securely after use and rotate provider credentials according to your
organization's policy.

Mock provider tests verify the fixed batch request and validated CSV contract,
including rejected partial, unexpected, archived, duplicate and invalid records,
credential/metadata omission, and file overwrite refusal. A real HubSpot
account, credential lifecycle and production acceptance are not yet verified.
