# Manual phone setup

This feature is an administrator-assisted manual connection workflow, not automatic device provisioning. It does not serve vendor-specific configuration documents or discover devices. The user must confirm the actual server address with the administrator. The advertised SIP host (PBX_EXTERNAL_HOST) is a NAT/signaling setting, not confirmation that a device can reach it; the default 127.0.0.1 is valid only on the same Windows host.

1. Sign in locally as an administrator, create the extension and select it in **Phone setup**. The current profile lists extension/authentication username, display name, advertised host, published SIP port, UDP, PCMU/PCMA, RFC4733 DTMF and one registered contact.
2. If the original credential was safely retained, use it. Otherwise choose **Generate new SIP password** and confirm the selected extension. The API atomically generates a 48-character random hex credential at the next draft revision. Capture it privately in your password manager; the existing password is never retrieved through this API. The new value is shown in the immediate response and cleared in the console after 90 seconds or navigation.
3. Confirm the new draft and plan a maintenance window. The engine must generate/apply the new snapshot before the new password works. The original password can remain in previous snapshots or backups; rotation does not revoke it at the engine until application.
4. For a lab phone set its SIP auth username and user account to the extension, server/port to the verified reachable address, transport UDP, codecs G.711 u-law/a-law, RFC4733 DTMF. Do not expose unencrypted SIP to the internet. Do not reuse the web administration credentials for SIP.
5. In the deferred live test phase check the contact, an internal call and bidirectional audio. Verify the old SIP password fails after the planned apply.

An assigned named user can see their own non-secret profile in **My extension**, not the current SIP password or an administration action. Phone credential rotation is administrator-only, uses the current optimistic revision, and records the actor and extension without the new credential. Previous draft recovery can reintroduce old credentials, so review before applying.

The automatic provisioning roadmap still includes encrypted delivery with one-time enrollment, verified vendor/model configuration templates, device inventory and controlled reprovisioning, secure TLS/SRTP and validation on actual phones.
