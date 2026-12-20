# Private internal text messaging

The user portal can exchange locally stored text between consenting, named
extension accounts. This is independent of the administrator-only Voxtelesys
SMS/MMS lab: it uses no SIP MESSAGE, carrier API, phone number, trunk, external
delivery, media retrieval, or carrier credit.

## Enable on the private HTTPS deployment

1. Review the [secure deployment](secure-deployment.md) or [WebRTC](webphone.md)
   guide. Use a separate private secure lab and trusted HTTPS certificates.
2. In that deployment's protected `.env`, set `PBX_INTERNAL_CHAT=1`.
   It is disabled by default. The server refuses enabled chat with the
   ordinary UDP/base configuration; the endpoints also require HTTPS.
3. Recreate the admin container using the same existing Compose overlay files
   and project name. For example, in an already prepared secure lab:
   `docker compose -f compose.yaml -f compose.secure.yaml up -d --build --wait admin`.
   Do not switch a working UDP or carrier stack to a secure transport simply to
   enable this development feature.
4. Sign in using an assigned user account. Open **Internal messages** and
   choose **Join internal messaging**. A second assigned user must do the
   same before either appears as an available peer.

Choose the other extension, send text, and use **Mark displayed messages as
read** to acknowledge the displayed incoming messages. The open page polls
every five seconds while visible; Refresh is also available. The sender can see
stored/read states, not verified human receipt. Leaving the page clears its
conversation and draft from the browser UI. There is no background delivery,
push notification, offline messaging, file sharing, group chat or end-to-end
encryption. Message text is rendered literally; links are not automatically
opened.

## Privacy, limits, lifecycle

- The server binds each membership to an opaque random current assignment ID.
  Both participants must be enabled assigned users and individually opted in.
  A recovery administrator or operations account cannot read conversations
  through the application API. The host operator still controls the database.
- Every operation checks the live named session and assignment in its database
  transaction. Messages and read receipts are constrained to the exact pair;
  a message ID alone never authorizes access. A stale peer ID cannot address
  a replacement account.
- Up to 1,000 characters (4,000 UTF-8 bytes) per message; ten sends per minute
  and 200 per day per active membership, based on retained records. Limits
  are not abuse-proof and do not grant any external sending privileges.
  A conversation shows the newest 100 retained messages.
- The single installation bounds retained messages to 10,000 globally and
  30 days, whichever is reached first. Expired rows are hidden on read;
  startup, send and hourly maintenance prune old rows. No delivery outside
  the server, automatic retries, or permanent message guarantees.
- Leaving explicitly deletes that member's retained messages from both views.
  Account disablement, role/extension change, password change/reset, MFA reset
  or centralized identity binding change also revoke membership and delete
  both views. Joining again creates an unrelated new membership. Switching the
  host feature off clears retained messages and memberships at admin startup.
- Message bodies and peer identities are excluded from general configuration
  audit metadata and portable encrypted configuration backups. Full-volume
  archives can contain the old protected SQLite state; restoration sanitizes
  chat membership and messages before opening the recovered deployment.
  Original archive copies and already displayed text cannot be remotely erased.
  SQLite and its full-volume archives require normal host disk/backup access
  controls and protection. Deletion is not a guarantee of forensic erasure.

## Acceptance

The isolated HTTPS API tests cover consent, sender and recipient scope, stale
sessions, exact read receipts, duplicate and malformed requests, rate/age
limits, disabling, reassignment and recovery. The disposable browser lab also
exercises actual portal join, peer selection, send/reply, literal-text display,
read receipt and opt-out. The [native browser chat assertions passed](https://github.com/WSIQ838/PBX/actions/runs/50680465224). That job subsequently failed the unrelated native WSS contact-qualification gate before incoming call acceptance. The [follow-up native browser job passed completely](https://github.com/WSIQ838/PBX/actions/runs/50681563020), including the incoming and relay-only phone checks after the signaling correction. No live
carrier traffic or real account data is used.
