# Call parking and pickup

This release implements up to nine opt-in, isolated **internal** parking lots and numeric ringing call pickup groups. The original 700 lot remains compatible. BLF subscriptions, carrier/queue/group parking, directed pickup by arbitrary extension and production call acceptance remain open. All settings are saved in the draft and require generating and restarting Asterisk when idle.

## Parking
1. Create two or more phone extensions, with internal DTMF transfers disabled, and assign them to one lot in **Call parking**. The lot's access and retrieval number range cannot overlap existing phone/service extensions. Available bases: 700, 720, 740, 760, 780, 800, 820, 840, 860, each with ten spaces (base+1 to base+10). Phones belong to at most one lot.
2. Set a 30–300 second timeout and a member phone to handle timeout calls. Keep parking/pickup membership consistent: a pickup group cannot mix members of different lots or members and nonmembers.
3. During a direct internal call between two members, use #72 to park the other party, listen for the announced space, and have another member of that same lot dial it (for example, 721–730 in lot 720).
4. Verify the timeout call rings the configured member directly for 25 seconds, regardless of forwarding/DND. If unanswered, it disconnects. This deliberate direct override avoids timeout loops and external forwarding; choose a staffed fallback phone.
5. Verify nonmembers and members of a different lot cannot retrieve slots, and a direct call across lots or with either unassigned party, an inbound/outbound trunk, a queue/group, a forwarded destination or a transfer-enabled bridge does not receive parking flags.

Any authorized member can retrieve any parked call in this lot, so only group trusted phones together. No confidential-call or per-call ACL is provided. Parking itself is not recording. Retrieve/disconnect all parked calls before any configuration apply or restart. The generated Asterisk parking lot uses isolated contexts and no public SIP or carrier routes to its park/retrieval extensions.

## Pickup
Assign two phone extensions the same group 1–63 in Extensions. Group 0 leaves the feature disabled. From an assigned phone, dial *8 while another in its group is ringing. This can pick up incoming calls ringing a group member, including calls delivered by routing services; the group boundary is based on phone assignments and not department labels. Test successful pickup, empty group, unassigned phone, and a different group. Confirm the pickup bridges to the expected caller.

## Validation
Check `parking show`, `dialplan show 701@pbx-parked`, `dialplan show 721@pbx-parked-720`, `core show application Pickup`, local extension routes and the loaded endpoint's group settings. Docker CI checks generated settings and module loading, including two separate lots and destination contexts. A separate disposable native SIP/RTP CI matrix now attempts internal parking, cross-lot rejection and post-retrieval two-way media and disconnect; the first [CI matrix](https://github.com/WSIQ838/PBX/actions/runs/50397061902) passed native slot 701 retrieval, cross-lot route denial and matching media (99/100 and 100/100 payloads), with clean teardown. The [corrected matrix](https://github.com/WSIQ838/PBX/actions/runs/50397916180) repeated the passing parking check alongside a passing blind transfer. The expanded matrix adds second-lot retrieval and ringing-call pickup tests (runtime pending). Timeout, external parking and physical endpoints still require native acceptance; do not treat a loaded dialplan as a verified parked call.

References: [Call parking](https://docs.asterisk.org/Configuration/Features/Call-Parking/), [res_parking options](https://docs.asterisk.org/Asterisk_22_Documentation/API_Documentation/Module_Configuration/res_parking/), [Call pickup](https://docs.asterisk.org/Configuration/Features/Call-Pickup/).
