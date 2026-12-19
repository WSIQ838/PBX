# Voicemail email notifications (optional)

The normal Compose deployment never sends email. Adding a mailbox address alone does not enable an SMTP relay. The separate `compose.smtp.yaml` overlay configures outbound TLS SMTP; it opens no listening port. Synthetic localhost TLS SMTP tests verify real TLS negotiation, SMTP authentication and delivery to an in-process test receiver for both STARTTLS and implicit TLS; no production mail is sent.

## Configure the relay only after approval

1. Obtain your approved mail relay hostname, authorized sender, account and SMTP credentials (for example, a dedicated account on your existing mail server). Use a DNS name matching its trusted certificate. Do not use the PBX recovery token or an email administrator password.
2. Save the SMTP password in a protected UTF-8 text file without a BOM outside the repository, restricted to the service operator and Docker. Do not place it in `.env` or in Git. Ensure the Asterisk container's non-root user can read the mounted file. On Windows, Docker Desktop must be permitted to share that directory. Use an app-specific credential and keep it out of screenshots and logs.
3. Add these settings to the existing local `.env`, using **your actual relay settings** (the example names below are deliberately nonfunctional):

   ```dotenv
   PBX_SMTP_HOST=smtp.example.invalid
   PBX_SMTP_PORT=587
   PBX_SMTP_MODE=starttls
   PBX_SMTP_USERNAME=pbx@example.invalid
   PBX_SMTP_FROM=pbx@example.invalid
   PBX_SMTP_PASSWORD_FILE=C:/PBX-secrets/smtp-password.txt
   ```

   For implicit SMTP TLS, configure mode `implicit` and the relay's TLS port (commonly 465). Plaintext SMTP and disabled certificate checking are not supported.

If your approved relay uses an organization-private CA rather than a publicly trusted certificate, place its **public CA certificate chain only** (PEM, no private key, maximum 256 KiB) in a protected file outside the repository. Set `PBX_SMTP_CA_FILE=C:/PBX-secrets/smtp-ca.pem` and include `-f compose.smtp-ca.yaml` after `-f compose.smtp.yaml` in **every** Compose command for that project. This explicitly replaces the notification adapter’s trust roots with the selected CA bundle only; hostname and certificate-chain verification remain mandatory. Do not use a server certificate/private key as a CA bundle. The mount is read-only and does not alter system, browser, SIP or other service trust. An invalid/missing bundle causes notification failure without deleting the voicemail.

4. In the administration console, open Voicemail, enter a verified recipient address for a mailbox, and explicitly select email audio attachment only if that recipient is authorized to receive its sensitive recordings. Save and generate a new configuration.
5. In an approved maintenance window, validate and rebuild/recreate the running Compose project with the overlay:

   ```powershell
   docker compose -f compose.yaml -f compose.smtp.yaml config --quiet
   docker compose -f compose.yaml -f compose.smtp.yaml up -d --build --wait
   ```

   Keep any other approved deployment overlay files in the command. Use the same project and preserve all named volumes. To disable the relay, remove its overlay and recreate the Asterisk service under the normal deployment configuration; clear mailbox addresses and regenerate if notifications should remain disabled.

## Data handling and limits

- Only the generated exact mailbox recipient allowlist is accepted. Multiple recipients, Cc/Bcc and user-supplied original message headers/body are not forwarded. The adapter sends a generic notification without caller metadata.
- With explicit consent, eligible mono 8 kHz PCM WAV audio up to three MB and three minutes may be included. Unsupported or oversized audio is omitted. If multiple mailboxes use the same recipient, all must opt in before the adapter may attach audio.
- TLS protects the relay connection, not end-to-end email storage or forwarding. Recipients may retain or forward voice data; apply your privacy and retention requirements before enabling attachments.
- A failed relay does not delete the original voicemail. There is no delivery queue, retry policy, per-message delivery dashboard, or bounce processing. The adapter emits a fixed failure-stage diagnostic (configuration, policy, validation, TLS, authentication, recipient/data refusal or network), with no message contents, private addresses, credentials or raw provider response.
- Keep SMTP credentials outside the repository and account for them in the separate host-secret recovery plan.

## Acceptance

Local protocol tests now pass STARTTLS and implicit TLS with a generated private CA, and refuse both an untrusted CA chain and a hostname mismatch **before SMTP authentication**. A dedicated native CI scenario now tests Asterisk voicemail-to-mailcmd delivery using an isolated SMTP peer with a generated CA, an actual synthetic SIP/RTP deposit, approved recipient, generic notice and exact PCM attachment verified against the owner-only voicemail mirror. No SMTP port is published. The [first native voicemail-mail run](https://github.com/WSIQ838/PBX/actions/runs/50441926944) recorded and retrieved 24,160 matching samples but notification delivery failed; [Diagnostic follow-up](https://github.com/WSIQ838/PBX/actions/runs/50442450646) confirmed the engine's mounts, CA, local DNS and recipient policy were correct, but Compose had recreated the admin container and removed the synthetic receiver. The receiver now starts after engine build with dependency recreation disabled; the [corrected native job](https://github.com/WSIQ838/PBX/actions/runs/50442833994) passed with 24,000 matching recorded audio samples, identical attachment PCM digest, authenticated private-CA STARTTLS, and verified read/unread/delete operations. Real provider delivery and authorized attachment policy acceptance remain deferred.

Use a dedicated internal mailbox and an authorized test recipient; leave public trunks disabled. Confirm notification-only delivery, explicit attachment delivery, certificate rejection with a deliberately unverifiable relay in an isolated lab, wrong credential failure, and original voicemail retrieval through *97 when delivery fails. Verify the approved provider's delivery logs. No production or real mail relay delivery is claimed.

Implementation reference: [Asterisk voicemail sample configuration (mailcmd and attach)](https://github.com/asterisk/asterisk/blob/master/configs/samples/voicemail.conf.sample).
