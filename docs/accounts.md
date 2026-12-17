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
| View own extension and internal directory | No (use administration screens) | No | Yes |
| Draft own DND, forwarding and ring time | No (use administration screens) | No | Yes |
| Change own password and enroll MFA | Named account only | Yes | Yes |

Permissions are enforced on API routes and constrained write models, not merely hidden screens. User updates use the existing optimistic revision check; they do not reload Asterisk. Enabled user account references block removal of their extension.

## Boundaries

This is a local development system, not hardened public identity infrastructure. The recovery token remains independently privileged and does not expire until rotated. Keep the admin port loopback-only. Named sessions are random and hashed at rest, expire after 30 minutes idle / eight hours maximum, and are revoked when credentials, roles, MFA or assignments change. Browser tokens are held in page memory rather than local storage. Passwords use salted scrypt (N=2^17, r=8, p=1). Login and credential-check attempts are bounded by account and deployment across five minutes; local throttling may temporarily lock out users and is not a substitute for remote abuse controls.

TOTP enrollment uses RFC 6238 time steps and rejects a previously accepted step; the seed must remain available to the verifier and is stored in the local permission-restricted SQLite database. Protect the whole state volume and recovery token; do not expose the console, account API, logs or backup over plaintext remote access. MFA is optional; mandatory enrollment policy, external identity providers, secure remote TLS, recovery codes, separate tenants and immutable audit are still pending. Departments are descriptive only. Authenticated operators can inspect global completed-call metadata, so assign this role carefully.

References:
- [OWASP password storage guidance](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html)
- [RFC 6238 (TOTP)](https://www.rfc-editor.org/rfc/rfc6238)
