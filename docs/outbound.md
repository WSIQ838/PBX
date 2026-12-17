# Outbound test route guardrails

This is a lab-only routing system. Only explicitly approved North American test destinations can be entered, and each permission belongs to one authenticated phone extension. There is no wildcard, arbitrary number forwarding, or emergency calling. Never use this build as a sole means of placing emergency calls.

In the admin console, choose **Outbound routes** and create an exact route with the selected trunk and optional unavailable-only failover. Existing permissions can be edited with their extension/dialed number fixed. Remove an old route if changing its identity.

- **Allowed at any time** is the migration default for an already approved test destination.
- **Allowed during weekly window** checks the selected days, local IANA time zone, and start/end times before attempting the trunk. Minute bounds are inclusive; an overnight interval belongs to its starting weekday. The window controls call start, not ongoing calls; no holiday or recurring calendar override is implied.
- **Disabled** rejects that exact dialed number even though the permission remains in the draft.
- **Maximum connected seconds** is 30–3600 seconds and defaults to 300 seconds. This cap also applies to previously saved test permissions when their configuration is regenerated. Dial ring timeout remains 45 seconds per attempt. The same cap is applied on the configured alternate trunk.
- The Asterisk Dial application's `i` option attempts to suppress local call-forwarding requests on the outgoing dial attempt; provider-side forwarding and billing are outside the PBX's control. `S(seconds)` limits connected duration after answer.

A saved change is an administrator-only audited draft change. Generate and apply/restart in an approved maintenance window. Route edits do not instantly stop an active call or change the running configuration.

This is not a fraud prevention guarantee, provider spend cap, concurrency limiter, or authoritative billing policy. A compromised endpoint could repeatedly place approved calls. Use provider-side spend and geographic limits, strong credentials, network ACLs and monitoring. An authorized number may still incur provider charges. Do not enter operational or emergency destinations while in development.

## Acceptance (deferred)

In an isolated approved test lab, validate rejection for disabled and out-of-window routes, authorization only on the assigned phone, daytime and overnight transitions (including DST), duration enforcement on both primary and failover routes, and rejection of unsolicited redirection. Verify that no call is sent for rejected routes and compare authorized test call records to the provider. No live carrier call was made in this implementation milestone.

Reference: [Asterisk Dial application](https://docs.asterisk.org/Asterisk_20_Documentation/API_Documentation/Dialplan_Applications/Dial/) and [GotoIfTime](https://docs.asterisk.org/Asterisk_21_Documentation/API_Documentation/Dialplan_Applications/GotoIfTime/).
