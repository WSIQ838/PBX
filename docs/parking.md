# Call parking and pickup

This release implements an opt-in, shared **internal** parking lot and numeric ringing call pickup groups. The system does not yet support multiple lots, BLF subscriptions, automatic parking of carrier/queue/group calls, directed pickup by arbitrary extension, or production call acceptance. All settings are saved in the draft and require generating and restarting Asterisk when idle.

## Parking
1. Create two or more phone extensions, with internal DTMF transfers disabled, and assign them to the parking lot in **Call parking**. The range 700–710 cannot overlap existing phone/service extensions while enabled.
2. Set a 30–300 second timeout and a member phone to handle timeout calls. Keep parking/pickup membership consistent: a pickup group cannot mix parking members and nonmembers.
3. During a direct internal call between two members, use #72 to park the other party, listen for the announced space, and have another member dial it (701–710).
4. Verify the timeout call rings the configured member directly for 25 seconds, regardless of forwarding/DND. If unanswered, it disconnects. This deliberate direct override avoids timeout loops and external forwarding; choose a staffed fallback phone.
5. Verify nonmembers cannot retrieve slots, and a direct call with either unassigned party, an inbound/outbound trunk, a queue/group, a forwarded destination or a transfer-enabled bridge does not receive parking flags.

Any authorized member can retrieve any parked call in this lot, so only group trusted phones together. No confidential-call or per-call ACL is provided. Parking itself is not recording. Retrieve/disconnect all parked calls before any configuration apply or restart. The generated Asterisk parking lot uses isolated contexts and no public SIP or carrier routes to its park/retrieval extensions.

## Pickup
Assign two phone extensions the same group 1–63 in Extensions. Group 0 leaves the feature disabled. From an assigned phone, dial *8 while another in its group is ringing. This can pick up incoming calls ringing a group member, including calls delivered by routing services; the group boundary is based on phone assignments and not department labels. Test successful pickup, empty group, unassigned phone, and a different group. Confirm the pickup bridges to the expected caller.

## Validation
Check `parking show`, `dialplan show 701@pbx-parked`, `core show application Pickup`, local extension routes and the loaded endpoint's group settings. Docker CI checks generated settings and module loading; the actual call/DTMF/timeout and unauthorized retrieval tests are deferred until the hardware test phase.

References: [Call parking](https://docs.asterisk.org/Configuration/Features/Call-Parking/), [res_parking options](https://docs.asterisk.org/Asterisk_22_Documentation/API_Documentation/Module_Configuration/res_parking/), [Call pickup](https://docs.asterisk.org/Configuration/Features/Call-Pickup/).
