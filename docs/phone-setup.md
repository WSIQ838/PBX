# Manual phone setup

Manual setup is administrator-assisted. The optional TLS-only lab additionally supports one-time HTTPS generic/Yealink V73/Grandstream GXP21xx enrollment; it does not discover devices. The user must confirm the actual server address with the administrator. The advertised SIP host (PBX_EXTERNAL_HOST) is a NAT/signaling setting, not confirmation that a device can reach it; the default 127.0.0.1 is valid only on the same Windows host.

1. Sign in locally as an administrator, create the extension and select it in **Phone setup**. The current profile lists extension/authentication username, display name, advertised host, published SIP port, UDP, PCMU/PCMA, RFC4733 DTMF and one registered contact.
2. If the original credential was safely retained, use it. Otherwise choose **Generate new SIP password** and confirm the selected extension. The API atomically generates a 48-character random hex credential at the next draft revision. Capture it privately in your password manager; the existing password is never retrieved through this API. The new value is shown in the immediate response and cleared in the console after 90 seconds or navigation.
3. Confirm the new draft and plan a maintenance window. The engine must generate/apply the new snapshot before the new password works. The original password can remain in previous snapshots or backups; rotation does not revoke it at the engine until application.
4. For a lab phone set its SIP auth username and user account to the extension, server/port to the verified reachable address, transport UDP, codecs G.711 u-law/a-law, RFC4733 DTMF. Do not expose unencrypted SIP to the internet. Do not reuse the web administration credentials for SIP.
5. In the deferred live test phase check the contact, an internal call and bidirectional audio. Verify the old SIP password fails after the planned apply.

An assigned named user can see their own non-secret profile in **My extension**, not the current SIP password or an administration action. Phone credential rotation is administrator-only, uses the current optimistic revision, and records the actor and extension without the new credential. Previous draft recovery can reintroduce old credentials, so review before applying.

The automatic provisioning roadmap still includes additional verified vendor/model configuration templates, device inventory and controlled reprovisioning, secure TLS/SRTP and validation on actual phones.


## Bulk SIP credential rotation

From **Phone setup → Bulk SIP password rotation**, select 2–100 existing
extensions, choose **Preview selection**, review the exact extension/name
list, then explicitly confirm **Rotate selected passwords**. Missing,
duplicated or stale selections refuse the whole operation. The non-secret
preview digest binds the exact set to the saved draft revision. The commit
generates a separate random 48-character password for every selected
extension in a single transaction, leaves all other configuration unchanged,
and creates one previous-draft recovery point. The audit records the named
administrator and number of rotated phones, never passwords.

Use a trusted private HTTPS session (or the original local-only isolated
lab) and a protected password manager. Save each new password from the
one-time masked response before applying; the UI can explicitly reveal
them. The response is automatically cleared after 90 seconds, on hidden
tab, refresh, sign-out or navigation, and can be cleared manually. Nothing
is automatically copied, downloaded, sent to the phones or published to
a generated snapshot. If visibility is lost during commit, the saved
rotation may still have completed; inspect the draft and rotate again
before applying if the credentials were lost.

Current SIP sessions and the running engine are unchanged. Invalidate
pending enrollment through the saved revision change, review and generate
the new snapshot, and use a planned maintenance apply. Manually update
the affected phones (or issue new approved one-time credentials) and verify
that each new registration works and the old secrets no longer authorize
registration after apply. Check the unselected phones still operate.
The disposable native SIP lab now automates those old/new credential checks,
third-phone isolation, two-way media and final deregistration after an
explicit generation and restart. Native CI result is pending.
Restoring the preceding draft can reintroduce old credentials; do not
apply a compromised rollback without rotating again. No physical device
reprovisioning or automatic restart is performed.

## One-time HTTPS enrollment

In the separate secure lab, generate the current TLS-only snapshot (matching current network configuration), select the extension and open **HTTPS device enrollment**. Select Generic JSON or the documented Yealink V73, Grandstream GXP21xx account-1 or Cisco MPP line-1 lab template, supplying the device MAC for each vendor format. Issue the link only when ready to configure the device. The actual profile includes the SIP password and must be fetched over trusted HTTPS; no password is placed in the URL. Treat the URL as a bearer secret equal to the credential, and do not email it, paste it into chat, include it in logs, or place it in a public HTML page. The administrator should explicitly rotate SIP credentials for a new device/owner before generating.

The URL can be claimed once during ten minutes, with the precise expected filename; requesting a different file does not consume it. New issuance for a phone revokes its previous link, and any revision/network mismatch invalidates enrollment. Revocation blocks future claims but cannot erase a password already delivered. Rotate/reapply credentials if a link or resulting profile is compromised. No raw URLs or profile passwords are stored in the enrollment table, which contains only token digests and metadata. No automatic enrollment against the default plaintext lab is allowed.

For Yealink phones that request a MAC-oriented CFG file, the initial V73 template uses account 1, the documented settings for TLS and compulsory SRTP, and the MAC-oriented filename. Enter the secure tokenized **base URL** only if firmware appends the filename; otherwise use the direct provided file URL for supported manual provisioning/import. Do not change existing production phones or factory defaults. The phone must already trust the admin/SIP certificates. The MAC is a filename selector, not cryptographic device attestation. Clear the provisioning URL after successful enrollment. A failed download after claim requires new issuance. Generic JSON is intended for compatible tooling, not a universal vendor provisioning format.

The Yealink template is based on vendor documentation; actual firmware versions, certificate trust, fetch sequence, registration and encrypted media require later testing. References: [Yealink V73 auto-provisioning guide](https://support-cdn.yealink.com/attachment/upload/attachment/2015-3-11/3/84f5d504-7f97-4b90-bbb2-8f0ab01dda61/Yealink_SIP-T2_Series_T4_Series_IP_Phones_Auto_Provisioning_Guide_V73_40.pdf), [SRTP settings](https://support-cdn.yealink.com/attachment/upload/attachment/2015-3-12/3/0b6dfc57-4dbb-457f-bc6a-a9504f3bde40/Yealink_SIP-T2_Series_T19P_T4_Series_IP_Phones_Auto_Provisioning_Guide_V72_25.pdf).


## Batch enrollment

After saving the device inventory, generate the current TLS/SRTP draft.
In **Phone setup → Batch HTTPS enrollment**, enter a comma-separated list
of 1–20 existing extension numbers assigned to supported vendor templates.
Manual-only inventory is not eligible. Review the device names, templates,
prior claim indication and any live pending links that will be replaced.
Explicitly confirm issuance. The reviewed revision, generated network and
selected device and token state must remain unchanged; a stale review must
be repeated. All selected links are created in a single transaction or none
are issued. The operation does not change the SIP credentials, device
settings, or running Asterisk snapshot.

Each result is masked until individually revealed, and automatically cleared
after five minutes or leaving/hiding the page. The server expires each URL
after ten minutes and accepts only its precise filename once. Keep URLs
private and use the documented vendor-specific procedure; never test a URL
in a browser before the device claims it. If the result is lost while
issuance completes, preview again and replace the expired/lost grants.
Issuing or revoking links cannot revoke a password already downloaded.
No automatic delivery, scheduled reprovisioning, device discovery,
firmware validation or public provisioning service is enabled.

### Grandstream GXP21xx (lab template)

The account-1 XML profile uses the documented GXP21xx configuration structure and P-values for activation, identity, authentication, SIP server and port, registration, TLS and compulsory SRTP. It is issued as `cfg<12 lowercase MAC hex digits>.xml`. A request for the prior binary filename or a model-wide fallback gets no file and does not consume the token. Use only for a dedicated lab account on firmware supporting this template. Verify that the device already trusts the HTTPS and SIP server certificates **and validates their server identities**, and that there is no stale outbound proxy or unrelated account configuration. Do not disable certificate checks. No certificate, provisioning-server, phone-admin, firmware or unrelated account settings are changed. As with Yealink, clear the temporary provisioning URL after a successful claim, or rotate credentials if exposed. The generated file contains a SIP password; keep it private and dispose of it securely.

References: [GXP21xx administration guide, configuration file download](https://www.grandstream.com/hubfs/Product_Documentation/gxp21xx_administration_guide.pdf), [GXP21xx vendor provisioning example, account settings](https://www.grandstream.com/hubfs/ZoomPhoneConfigGuide_GrandstreamGXP21xx.pdf). Only the applicable account P-values are used, not provider-specific settings from the example. Source checks do not establish firmware interoperability, certificate handling or real encrypted media.

### Cisco 6800/7800/8800 Multiplatform Firmware (MPP) (lab template)

Use only on a dedicated approved test phone with compatible **MPP** firmware,
not Enterprise/CallManager firmware. The line-1 flat-profile XML sets the
line identity, SIP authentication and proxy, registration, TLS and required
secure calls. It enables the phone's Secure Call service and requests SRTP
on line 1; review this setting on a dedicated single-line lab device.
It does not modify trust stores, firmware, admin credentials or other line
accounts. Check the firmware's TLS server identity validation, supported
codecs and absence of stale routes before setup.

The file is named `cisco-<12 lowercase MAC hex digits>.xml`. Use the complete
HTTPS file URL for the phone's explicit manual Profile Rule/resync (do
not assume it will append a filename). This is a one-time profile, not
continuous/retryable provisioning; clear that temporary rule after the
claim. Do not browse the link first or use a production phone. Establish
trusted HTTPS and SIP certificate validation and verify required SRTP in
both directions before accepting the template. MAC is a filename selector,
not device authentication. No physical Cisco firmware has been tested.

References: [Cisco MPP XML reference](https://www.cisco.com/c/en/us/td/docs/voice_ip_comm/cuipph/MPP/common/xml_ref_guide/tpcc_b_xml-command-ref.html),
[Cisco MPP provisioning guide](https://www.cisco.com/c/en/us/td/docs/voice_ip_comm/cuipph/MPP/8800/english/provisioning/p881_b_mpp-8800-provisioning-guide/p881_b_mpp-8800-provisioning-guide_chapter_00.pdf),
[Cisco MPP administration guide](https://www.cisco.com/c/en/us/td/docs/voice_ip_comm/cuipph/MPP/common/ag_desk_mpp_6800_7800_8800/tpcc_b_cisco-ip-desk-phone-multiplatform.pdf).

### Poly VVX UC Software 6.4 (manual lab template)

Select **Poly VVX UCS 6.4 line-1 manual CFG** only for an isolated, compatible
VVX running the documented OpenSIP/UC Software registration mode, with the
standard TLS SIP port **5061**. The profile sets the first registration's
address, authentication, label, registrar, required TLS and required SRTP.
It disables the line's configured outbound proxy and Microsoft-style
best-effort SRTP negotiation, and does not modify its trust store, firmware,
admin password, other lines or provisioning URL. Review the phone's
existing settings, particularly other registrar/proxy entries and media
security settings, before using the dedicated single-line lab device.

Issue the one-time exact MAC-oriented `poly-<12 lowercase MAC hex digits>.cfg`
link. Download it once with a trusted HTTPS browser, then import that
credential-containing XML CFG via the phone's secure web administration
configuration import. Do not enter it as a recurring provisioning-server
URL. Keep the downloaded file private and remove unnecessary copies after
the manual import. The one-time link is not proof of device identity. Do not
disable certificate validation; independently verify the SIP certificate
identity, registration, signaling and required SRTP media with the target
firmware. No production phone or actual firmware has been tested.

References: [Poly UC Software 6.4.0 Administrator Guide](https://kaas.hpcloud.hp.com/pdf-public/pdf_9122088_en-US-1.pdf)
(registration parameters, pp. 281–297), [HP VVX manual CFG import example](https://support.hp.com/ch-de/document/ish_8728237-8723805-16?fallbackLocale=us-en&validated=true)
(XML structure and import procedure only, not the example's service settings).

## Managed device inventory

In **Phone setup**, select an extension and record its approved asset tag, model,
unicast MAC address and setup template. One record per extension, one unique MAC
and one case-insensitively unique asset tag; administrator-only access. A removed
extension can leave an orphan inventory record, which is clearly flagged and may
be removed by an administrator. This information is manually entered, not device
discovery or MAC-based authentication.

For a record using a vendor template, the one-time enrollment API requires the
same template and normalized MAC. When the exact profile is downloaded, the
inventory records the claim time and draft revision; a matching generated
snapshot at the same revision can be reported as current. This is evidence of
profile download only, not of installation, certificate verification, SIP
registration or which device claimed the bearer link. Manual records have no
verified claim. Refresh to see status; no live monitoring is implied.

Saving or removing an inventory record invalidates that extension's outstanding
one-time link and clears its prior claim status. It does not delete the SIP
extension, modify routing or rotate its existing SIP password. To remove a
device's access, rotate the SIP password and apply the new configuration during
a controlled maintenance window. A full-volume backup preserves inventory
metadata but clears claim state and pending enrollment during restoration;
portable configuration archives omit inventory entirely and clear local inventory
on restore. Re-inventory devices after a portable restore.


## Restricted busy lamp field (BLF)

In **Extensions**, an administrator may assign a list of up to 20 other existing internal extensions as BLF targets for one phone. The monitored extension must also opt in to **Share busy lamp status with individually authorized SIP watchers**. This is separate from coarse web directory presence; both default to off. A user can change their own sharing preference but not their watcher list.

Save, generate and apply the current configuration. The generated PJSIP endpoint has a subscriber-specific `subscribe_context` for its exact approved targets, and that context contains only hints, with no dialing priorities or includes. A watcher configures each approved internal extension as a SIP BLF/line key on a compatible phone. Status, display, subscription behavior and firmware support vary; actual devices must be tested. A target disabling sharing or an administrator removing authorization requires a controlled apply to revoke the engine permission, so do not treat a saved draft as an immediate live revocation. Existing SIP voicemail MWI is separate.

[Native isolated SIP dialog-info acceptance passed](https://github.com/WSIQ838/PBX/actions/runs/50539234442) with exact authorized idle/busy/idle transitions, denied unrelated watcher/unshared target, actual paired RTP and explicit terminated subscription. Actual hardware acceptance and real-host controlled revocation remain pending. Asterisk 22 reference: [PJSIP endpoint subscribe_context option](https://docs.asterisk.org/Asterisk_22_Documentation/API_Documentation/Module_Configuration/res_pjsip/#subscribe_context).

### Bulk inventory import

In **Phone setup → Bulk device inventory import**, paste a UTF-8 CSV of
reviewed device metadata with exactly this header:

```csv
extension,asset_tag,model,mac,template
100,DESK-001,Poly VVX,001122334455,poly-vvx-ucs64
101,DESK-002,Yealink,001122334456,yealink-v73
```

Templates: `manual`, `yealink-v73`, `grandstream-gxp21xx`, `cisco-mpp`,
`poly-vvx-ucs64`. Existing extensions must already be configured. The
import is administrator-only, bounded to 500 rows/64 KiB, normalizes unicast
MACs, and detects duplicate extensions, MACs and case-insensitive asset tags
both inside the CSV and against the existing inventory. Identical existing
records are unchanged; different existing records, unknown extensions and
capacity overflow block the entire operation (there is no update/delete mode).
Preview shows additions, conflicts, and outstanding links that would be
revoked. Apply is explicit and atomic, bound to the current configuration
revision, exact previewed rows, existing inventory versions and affected
stored enrollment state. If a relevant pending link changes, preview again.

Import creates inventory metadata only, revokes outstanding enrollment
links for newly inventoried extensions, and cannot expose or change SIP
passwords, call routes, carrier permissions or actual devices. This is a
private migration/administration workflow, not network discovery,
continuous provisioning or login to devices.
