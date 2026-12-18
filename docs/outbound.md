# Outbound test route guardrails

This is a lab-only routing system. Each permission belongs to one authenticated phone extension and approves one exact test destination. North American routes retain their original format validation. Non-NANP international-format test permissions are separately enabled only under the restrictions below. There is no wildcard, arbitrary number forwarding, or emergency calling. Never use this build as a sole means of placing emergency calls.

In the admin console, choose **Outbound routes** and create an exact route with the selected trunk and optional unavailable-only failover. Existing permissions can be edited with their extension/dialed number fixed. Remove an old route if changing its identity.

- **Allowed at any time** is the migration default for an already approved test destination.
- **Allowed during weekly window** checks the selected days, local IANA time zone, and start/end times before attempting the trunk. Minute bounds are inclusive; an overnight interval belongs to its starting weekday. The window controls call start, not ongoing calls; no holiday or recurring calendar override is implied.
- **Disabled** rejects that exact dialed number even though the permission remains in the draft.
- **Accept exact NANP forms** is a separate opt-in on an individual route. It allows the same ten-digit number, the 1-prefixed form and the +1-prefixed form, all through the single saved route's status, schedule, admission, destination, trunk, failover and duration limit. It does not authorize any other number, infer a provider format, normalize international numbers or add wildcard dialing. An overlap with another route for the same extension is rejected, even if one route is disabled. Existing routes keep exact-only behavior by default.
- **Maximum connected seconds** is 30–3600 seconds and defaults to 300 seconds. This cap also applies to previously saved test permissions when their configuration is regenerated. Dial ring timeout remains 45 seconds per attempt. The same cap is applied on the configured alternate trunk.
- The Asterisk Dial application's `i` option attempts to suppress local call-forwarding requests on the outgoing dial attempt; provider-side forwarding and billing are outside the PBX's control. `S(seconds)` limits connected duration after answer.

A saved change is an administrator-only audited draft change. Generate and apply/restart in an approved maintenance window. Route edits do not instantly stop an active call or change the running configuration.

## Optional exact international test permission

The default global switch is **off**, and saved international permissions
render only a rejection until it is explicitly enabled and the engine is
regenerated/applied. Select the international format for a single approved
non-NANP test number. The leading-plus dialed and provider number must be
identical, contain 7–15 digits after the plus, begin with a digit 2–9, and
have no prefixes, aliases or rewriting. This is syntax validation only,
not country assignment, geographic restriction, or number ownership.

An international permission must be scheduled (or disabled), with at most
300 connected seconds. Before enabling the global international switch,
set a positive global daily reserved-duration limit sufficient for any
active route, and finite outbound channel caps on every active primary
and failover trunk used by an international route. The existing per-extension
and system-wide attempt, spacing, concurrency and unavailable-only failover
rules still apply. Disabling the global switch rejects all international routes
after applying a new snapshot; it does not disconnect active calls.

Use only an independently authorized test destination after reviewing carrier
international permissions, country restrictions, spend limits, and safe cutover.
This code sends the exact saved number; it does not imply the carrier will
accept it, does not determine call pricing and does not enable emergency
calling. No actual international call was made.

## Local admission limits

All approved external routes also pass through the private outbound admission subroutine before the first trunk attempt. Defaults are conservative: three admitted channels system-wide, one per extension, ten admissions per extension per UTC calendar day, and at least 30 seconds between admitted attempts on that extension. The administrator can adjust these bounded values in **Outbound routes → Outbound admission limits**. An unavailable-only failover shares the original admission and connected-duration limit; it does not allocate another local admission. A named mutex serializes admission checks and channel-group reservation. Contention, a malformed persistent record, missing required dialplan function or failed database verification denies the attempt rather than widening authorization.

Attempt counts and timestamps are stored in Asterisk's local AstDB in the engine data volume. They count admitted starts even if the trunk ultimately fails, reset the daily count at UTC midnight, and persist across ordinary engine restarts. Clearing/restoring the AstDB, clock changes and other engine instances affect the counter. Channels remain in the admission groups until hangup. This is a single-engine, exact-route lab control, not a provider spend cap, carrier-side concurrency guarantee or authoritative billing policy. A compromised endpoint may still use its allowed routes within the local limits. Use provider-side spend and geographic limits, strong credentials, network ACLs and monitoring. An authorized number may still incur provider charges. Do not enter operational or emergency destinations while in development.

## Optional per-trunk outbound capacity

Set an explicit bounded local channel limit on an individual trunk. When any cap is enabled, each paid Dial reserves its trunk group under a private mutex; a full primary trunk is denied, not rerouted. Only an actual unavailable primary Dial can use the selected failover, which independently checks its limit before dialing. This is a single-engine outbound channel count, not carrier capacity or a spend guarantee; prior admission counts/reservations are not refunded for later denial. See [Voxtelesys trunk preparation](voxtelesys-setup.md).

## Optional global daily reservation limit

For an additional conservative circuit breaker, set **Global daily reserved
call seconds** (zero disables it, the default). Every admitted start reserves
its full configured maximum connected duration once, including starts that
later fail to connect. An unavailable-only failover shares that reservation.
The engine reads and verifies a persisted UTC-day counter under the same
admission mutex, denies when the proposed total exceeds the configured bound,
and persists the new reservation before allowing the attempt. Malformed or
future-dated data, invalid duration arguments or failed write verification deny.
There are no refunds for short calls, failed calls or subsequent admission
failures; this deliberately errs toward denying attempts.

This separate counter tracks reservations only while enabled, based on the
UTC day of admission. It is not measured call duration, pricing, a dollar
budget, a carrier spend cap or a billing ledger. Calls can span midnight;
clock changes, restoring AstDB, another engine, disabling the rule or partial
storage failure affect accounting. Start using it at the beginning of an
approved test day rather than relying on historical calls. Provider-side
limits, reconciliation and verified emergency routing remain separate.
The [disposable admission lab](https://github.com/WSIQ838/PBX/actions/runs/50221178103) passed reservation, quota refusal and malformed-state checks without any provider account or external call.

## Acceptance (deferred)

In an isolated approved test lab, validate rejection for disabled and out-of-window routes, authorization only on the assigned phone, daytime and overnight transitions (including DST), duration enforcement on both primary and failover routes, and rejection of unsolicited redirection. Verify local concurrency, daily attempts, restart persistence, UTC midnight and minimum-spacing behavior with authorized isolated test calls. The Docker CI fixture uses only synthetic Local channels into the admission subroutine with no SIP trunk or external dial. Verify the optional exact three dial forms use one permission and that unapproved extensions/numbers and disabled aliases do not dial. Verify that no call is sent for rejected routes and compare authorized test call records to the provider. No live carrier call was made in this implementation milestone.

Reference: [Asterisk Dial application](https://docs.asterisk.org/Asterisk_20_Documentation/API_Documentation/Dialplan_Applications/Dial/) [GotoIfTime](https://docs.asterisk.org/Asterisk_21_Documentation/API_Documentation/Dialplan_Applications/GotoIfTime/), [TRYLOCK](https://docs.asterisk.org/Asterisk_24_Documentation/API_Documentation/Dialplan_Functions/TRYLOCK/), [GROUP_COUNT](https://docs.asterisk.org/Asterisk_20_Documentation/API_Documentation/Dialplan_Functions/GROUP_COUNT/) and [AstDB functions](https://docs.asterisk.org/Configuration/Functions/Asterisk-Dialplan-Function-Examples/).

## Offline carrier usage comparison

For a conservative, operator-normalized local CDR comparison, see [offline carrier usage comparison](carrier-reconciliation.md). It is read-only with respect to PBX/carrier state, does not enforce carrier spend or approve billing, and requires manual review of ambiguous or missing records.
