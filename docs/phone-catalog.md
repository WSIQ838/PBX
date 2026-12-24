# Phone catalog

Devices named on the [3CX supported phone list](https://www.3cx.com/sip-phones/)
(page dated 1 July 2026). **This is a target list, not a compatibility claim.**
None has been tested with this PBX.

Setup column:
- `manual`: try entering SIP settings by hand (see [setup sheet](phone-models.md))
- A template name: an existing template that may apply; firmware must be checked
- `not set up`: this PBX has no documented way to configure it yet

Where 3CX writes "and others", only the named models are listed.

## Listed by 3CX as preferred

| Brand | Type | Models | Setup |
|---|---|---|---|
| Fanvil | Router and desk phones | V62, V63, V64, V65, X210-V2, X210i-V2 | manual |
| Fanvil | Desk phones | X1, X2, X3, X4, X5, X6, X7, X210 (X and XU series) | manual |
| Fanvil | Standalone router (SBC) | A710 | not set up (3CX-specific role) |
| Fanvil | Wi-Fi portable | W610W, W611W, W620W | manual |
| Fanvil | Hotel | H2, H3, H4, H4W, H5, H6W | manual |
| Fanvil | DECT | W710D | not set up |
| Snom | Desk phones | D812, D815, D862, D865, D715, D735, D785, D120, D140, D150, D315, D385, SP800 | manual |
| Snom | Hotel | HD100, HD101, HD350W, HD351W, HM201 | manual |
| Snom | DECT | M300, M400, M500, M900 | not set up |
| Yealink | T5 | T53, T53C, T53W, T54W, T57W, T58W | manual |
| Yealink | T4 | T42S, T46S, T48S | `yealink-v73` |
| Yealink | T4 | T46U, T48U | manual |
| Yealink | T3 | T30P, T31P, T31G, T31W, T33P, T33G, T34W | manual |
| Yealink | T7 and T8 | T73U, T73W, T74U, T74W, T77U, T85W, T87W | manual |
| Yealink | AX | AX83H, AX86R | manual |
| Yealink | DECT | W60B, W70B, W75DM, W80DM, W90DM | not set up |

## Listed by 3CX as supported with limitations

| Brand | Type | Models | Setup |
|---|---|---|---|
| Gigaset | DECT | N670 IP PRO, N870 IP PRO, N720 DECT Manager | not set up |
| Grandstream | Desk phones | GRP2613, GRP2615 (GRP26 series) | manual |
| Grandstream | Desk phones | GXP16 and GXP17 series | manual |
| Grandstream | Desk phones | GXP21 series | `grandstream-gxp21xx` |
| Htek | Desk phones | UC802, UC803, UC923 (UC8/UC9 series) | manual |
| Poly | Desk phones | VVX 150, 250, 301, 311, 350, 401, 411 | `poly-vvx-ucs64` (file import) |
| Yealink | T1 and T2 | T19 E2, T19P E2, T21 E2, T21P E2, T23P, T23G, T27P, T27G | `yealink-v73` |
| Yealink | T4 | T41P, T42G, T46G, T48G | `yealink-v73` |

## Doorphones, paging, conference and headsets

| Brand | Type | Models | Setup |
|---|---|---|---|
| CyberData | Doorphones | Series not specified | not set up |
| Fanvil | Doorphones and intercom | i10S, i20S, i31S, i56A, i61, PA2 | not set up |
| Grandstream | PA speaker | GSC3505, GSC3510 | not set up |
| Grandstream | Doorphone | GDS3705, GDS3710 | not set up |
| Snom | Conference and paging | C520 WiMi, PA1+ | not set up |
| Yealink | Conference | CP925, CP965 | manual |
| Jabra, Yealink | Headsets | Models not specified | connects to a phone or computer, not to the PBX |

## Gateways and analog adapters

| Brand | Type | Models | Setup |
|---|---|---|---|
| Grandstream | FXS gateway | GXW4216, GXW4224, GXW4232, GXW4248 | not set up |
| Grandstream | FXS adapter | HT801, HT802, HT812, HT814, HT818 | not set up |
| Grandstream | FXO gateway | GXW4104 | not set up |

## Listed by 3CX as legacy (manual setup, no 3CX support)

| Brand | Models | Setup |
|---|---|---|
| Avaya | 9601, 9608G, 9611G, 9621G, 9641G | manual (may need SIP firmware) |
| Aastra | 6730i, 6731i, 6739i, 6751i, 6753i, 6755i, 6757i | manual |
| Cisco | 7940, 7941, 7960, 7961 | manual (may need SIP firmware) |
| Cisco | SPA302, SPA508G, SPA525G, SPA525G2 | manual |
| Fanvil | X1, X3, X5, C400, C600, iW30 | manual |
| Grandstream | End-of-life GXP models (not specified) | manual |
| Poly | VVX 300, 310, 400, 410, 500, 600 | `poly-vvx-ucs64` (file import) |
| Snom | 300, 320, 360, 370, 820, 821, 870, Meeting Point | manual |
| Snom | M700 (DECT), PA1 | not set up |
| Yealink | T19P, T20P, T21P, T22P, T26P, T28P, T32G, T38G | manual |
| Yealink | W52P, W56P (DECT) | not set up |
