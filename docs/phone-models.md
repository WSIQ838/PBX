# Common phone setup sheet

**None of these models has been tested on physical hardware with this PBX.**
Model lists are a starting point. Confirm firmware support with the vendor and
test one phone before deploying more. See [phone setup](phone-setup.md).

## Which template to choose

| Phones | Template | Notes |
|---|---|---|
| Yealink T2 and T4 series on compatible firmware (for example T21P, T23G, T27G, T29G, T41S, T42S, T46S, T48S) | `yealink-v73` | Based on the V73 guide. Check newer firmware carefully. |
| Grandstream GXP2130, GXP2135, GXP2140, GXP2160, GXP2170 | `grandstream-gxp21xx` | Account 1 only. |
| Cisco 6800, 7800 and 8800 with Multiplatform (MPP) firmware | `cisco-mpp` | Not for Enterprise/CallManager firmware. |
| Poly VVX on UC Software 6.4 (for example VVX 150, 250, 350, 450) | `poly-vvx-ucs64` | Manual file import. TLS port 5061 only. |
| Other Yealink (T3, T5 series), other Grandstream (GXP16xx, GRP26xx), Fanvil, Snom, other Poly | `manual` | Enter the settings below on the phone. |
| Softphones such as MicroSIP, Zoiper or Linphone | `manual` | Feature support varies by app and edition. |

Vendor templates work only in the TLS/SRTP deployment with HTTPS enrollment.

## Manual settings (default local lab)

| Setting | Value |
|---|---|
| SIP server | The PBX address the phone can reach |
| Port | 5060 (or your `PBX_SIP_PORT`) |
| Transport | UDP |
| User name and authentication name | The extension number |
| Password | That extension's SIP password |
| Codecs | G.711 u-law and a-law |
| DTMF | RFC 4733 (RFC 2833) |

By default SIP listens only on `127.0.0.1`, so desk phones cannot connect.
See [Windows lab](windows-lab.md) before changing `PBX_BIND_IP`. Never expose
unencrypted SIP to the internet.

## Adding many phones

Edit [phone-inventory-template.csv](phone-inventory-template.csv): keep the
rows you need, use your real extensions, asset tags and MAC addresses, then
paste it into **Phone setup → Bulk device inventory import** and preview.
The extensions must already exist. The `REPLACE_MAC` placeholders are invalid
on purpose, so an unedited file is rejected.
