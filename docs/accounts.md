# Local named accounts

## Setup

1. Open the loopback administration console on the PBX host and use the local recovery token from `.env`.
2. Create a named administrator in User accounts. Use a unique strong password of at least 14 characters, different from the SIP password. Do not share the recovery token.
3. Sign out, sign in with the named account, and open My security. To enable MFA, confirm the password, manually add the setup key to an authenticator app (TOTP, SHA-1, six digits, 30-second interval), verify the current code, then sign in with the next code. Enrollment expires after ten minutes and revokes all prior sessions.
4. Create operators or users as appropriate. A user account must reference an existing extension. Each extension has at most one enabled user account. Account edits revoke sessions; initial passwords should be changed privately by the recipient.
5. If an authenticator is lost, use the local recovery token to reset that account's MFA and revoke prior sessions. Reenroll immediately.

## Permission matrix

| Capability | Recovery / administrator | Operator | Extension user |
| --- | --- | --- | --- |
| Edit PBX configuration, generate snapshot or restore draft | Yes | No | No |
| Manage accounts / assignments | Yes | No | No |
| Reset another account's MFA | Recovery only | No | No |
| View engine and global completed-call history | Yes | Yes | No |
| View and preview completed call recordings | Yes | No | No |
| View own extension and internal directory | No (use administration screens) | No | Yes |
| Draft own DND, forwarding and ring time | No (use administration screens) | No | Yes |
| Change own password and enroll MFA | Named account only | Yes | Yes |

Permissions are enforced on API routes and constrained write models, not merely hidden screens. User updates use the existing optimistic revision check; they do not reload Asterisk. Enabled user account references block removal of their extension.

## Boundaries

This is a local development system, not hardened public identity infrastructure. The recovery token remains independently privileged and does not expire until rotated. Keep the admin port loopback-only. Named sessions are random and hashed at rest, expire after 30 minutes idle / eight hours maximum, and are revoked when credentials, roles, MFA or assignments change. Successful named password sign-ins may retain only their short-lived account session token in tab-scoped session storage to survive a page refresh. The server revalidates the session when restoring it. Recovery tokens, passwords, and MFA-enrollment-only sessions are not stored there. Explicit logout and credential changes clear the saved token; session storage is accessible to same-origin JavaScript and browser tab restoration may retain it. The server's existing idle and maximum session limits remain authoritative. Passwords use salted scrypt (N=2^17, r=8, p=1). Login and credential-check attempts are bounded by account and deployment across five minutes; local throttling may temporarily lock out users and is not a substitute for remote abuse controls.

TOTP enrollment uses RFC 6238 time steps and rejects a previously accepted step; the seed must remain available to the verifier and is stored in the local permission-restricted SQLite database. Protect the whole state volume and recovery token; do not expose the console, account API, logs or backup over plaintext remote access. MFA is optional by default and may be required by the host policy described below; external identity providers, production remote access hardening, recovery codes, separate tenants and immutable audit are still pending. Optional [signed audit checkpoints](audit-checkpoints.md) can independently authenticate exported retained events and compare overlaps, but do not make the live database immutable. Departments are descriptive only. Authenticated operators can inspect global completed-call metadata, so assign this role carefully.

References:
- [OWASP password storage guidance](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html)
- [RFC 6238 (TOTP)](https://www.rfc-editor.org/rfc/rfc6238)


## Mandatory named-account MFA policy

An operator may set `PBX_MFA_POLICY` in the existing private host `.env` file. The default `optional` preserves prior behavior. `privileged` requires TOTP for named administrator and operations-monitor accounts; `all` requires it for every named account including assigned extension users. Invalid values refuse admin startup rather than silently weakening policy.

Recreate the admin service during an approved maintenance window (preserve the same project and all of its deployment overlay files):

```powershell
docker compose up -d --force-recreate --no-deps admin
```

Do not use the command above unmodified if you have selected optional Compose overlays; include those same files. This host setting is independent of the generated Asterisk dialplan and of the portable configuration backup. It applies to existing sessions at the next protected request.

A named user without MFA can sign in with the password, see only My security, start/confirm TOTP enrollment and sign out. Role-protected state, provisioning, playback, operations, personal portal and password-change requests reject this setup-only session. Confirmation revokes all named sessions and requires a new sign-in with a fresh authenticator code. Recovery reset also revokes sessions; a required user is restricted again until re-enrollment.

The local recovery token is independently exempt to prevent total lockout. Protect it with strict host/network access and a password manager or offline secret storage; it is not a named MFA session. Keep the admin port loopback-bound and use the approved HTTPS overlay where appropriate. Enrollment starts from a valid password: establish the user's identity and provision their initial credential securely to prevent the wrong person from enrolling first. No centralized IdP or hardware-key policy is claimed.

The automated tests exercise existing sessions when policy changes, role coverage, restricted sign-in, valid enrollment, reset and recovery exemption. No user account or running Windows deployment was modified.

## Private directory preferences

The personal portal lists existing phone extensions and supports search, favorites-only filtering and persisted per-account favorites. Favorites are limited to other existing internal extensions, follow the extension number, and cannot be viewed or changed by another named user. Reassigning or disabling the account clears its favorites. Favorites are included in the offline state-volume archive but not the portable configuration/account archive; restoring the latter resets favorites.

Phone status sharing is disabled per extension by default. Administrators and the assigned extension user can change the checkbox in the saved draft. Opt-out immediately hides the status in the directory; opt-in becomes reportable after a matching snapshot is generated and loaded and telemetry is fresh. Displayed states are coarse endpoint states (idle, busy, unavailable, unknown or private), not person-level availability, and do not disclose contact IPs, dialed numbers or caller identity. A stale, unmatched or missing report yields unknown, not online. User preferences remain draft changes; use the usual controlled apply process. No external address book or Outlook synchronization is implemented.

## My external contacts

Each enabled, named extension user can save up to 100 private contact names and unique international-format telephone numbers (leading plus and 7–15 digits). Search, edit or remove them in **My extension → My external contacts**. Updates and removals are checked against the contact version, so stale edits require a refresh. Other users, operators and normal administrator/recovery APIs cannot read or alter this address book. This is not an outbound dial list: adding a contact never creates a route, sends an SMS or places a call.

Contacts are stored in the local account database; they are not included in the portable configuration-only archive or configuration revision history. A full encrypted volume backup includes the account database, so protect it accordingly. Disabling an account or changing its assigned extension/role removes its current private address book, and restoring a portable configuration/account archive recreates accounts with empty address books. This deletion is logical, not guaranteed secure erasure from database pages or existing backups. Use the trusted local/HTTPS portal and store only contact data you are authorized to keep. The user interface clears its in-memory contact data when leaving the portal or signing out. Contact names and numbers are not recorded in the configuration audit log.

### Import my external contacts

Use **My extension → Import my external contacts** to choose or paste a
UTF-8 CSV (up to 64 KiB and 100 rows) with the exact header `name,number`
and unique international-format numbers. Preview shows adds, unchanged
entries and conflicting names. Select **Allow reviewed name updates** only
when intended. Confirm the reviewed import to apply all changes in one
transaction; unrelated contacts remain unchanged, and no new contact
grants calling or messaging permission. A changed session, draft revision,
address book, import or selection invalidates the preview; preview again.
The uploaded CSV and preview are not stored by the server. Names and numbers
are not written to configuration audit or the shared directory. The UI
clears import data and the preview on navigation, sign-out or tab hiding.
If interrupted during apply, refresh the address book before retrying.
The API tests passed; native HTTPS browser acceptance is added and pending.

## Shared company directory

**Shared directory** is distinct from internal extensions and private address books. Administrators (including the recovery administrator) can add, search, update and remove up to 500 organization-approved business contact names and unique international-format numbers. Enabled assigned extension users can read/search them; operations monitors and unauthenticated clients cannot access the directory. Changes are version checked, take effect immediately without a new draft or restart, and record the actor and opaque ID, not the name or number. No contact grants outbound permission, initiates a call, sends a message or changes carrier configuration.

This is a single-organization PBX, not a tenant-scoped CRM. Publish only information approved for all assigned users. Private contacts are not copied into the shared directory. The view clears data when leaving it or signing out. Shared contacts are included in portable encrypted configuration archives and full-volume backups. A configuration restore replaces the target shared directory, including clearing it when restoring an older archive that predates this feature. Export a current protected archive first; ordinary draft rollback does not restore shared contacts.

## Optional organization sign-in

The [private OIDC integration](oidc.md) allows explicitly mapped named accounts with an already enrolled local authenticator to authenticate via a reviewed identity provider, then verify a fresh PBX TOTP code. Local password and recovery-token access remain available; organization identity does not assign PBX roles or extensions.

Administrators may also import an approved UTF-8 CSV snapshot from a CRM through the [directory import workflow](directory-import.md), including an optional [read-only HubSpot snapshot connector](hubspot-directory.md). Assigned users cannot import or modify shared contacts.

### Temporary declared availability

An assigned user who enables presence sharing in their saved extension
preferences can separately publish Available, Away, Busy or In a meeting for
15–480 minutes, or clear the status. This appears in the internal directory
separately from the coarse reported SIP endpoint state and is self-declared,
not evidence of attendance or reachability. No routing, queue, DND or forwarding
state changes. It is immediately scoped to the saved current configuration and
expires automatically with time or any new configuration revision; changing the
account assignment, disabling the account or restoring backups also invalidates
it. No user-provided status message, history or external distribution is
implemented. Refresh the directory to see current values; availability expiry is
also interpreted when the UI renders. Private presence settings remain private.

Optional [calendar availability connector](calendar-presence.md) permits an explicitly consenting assigned user to issue a revocable, write-only, short-lived busy/free capability. Separate from both declared availability and SIP device state; no routing effects, calendar identities or meeting contents.
