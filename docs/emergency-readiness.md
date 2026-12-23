# Voxtelesys fixed-location emergency-service inventory — preview only

**Emergency dialing remains disabled.** Never use this development system
as the sole means of emergency access. Retain an independent working phone
service; the inventory is not E911 provisioning, dispatchable-location
verification, compliance certification or live-call acceptance.

## Provider and regulatory review

Voxtelesys documents assigning E911 to a telephone number, choosing its
registered address, entering an SMS notification destination and optionally
associating a trunk group in the [provider E911 portal guide](https://voxtelesys.com/tutorial/voxtelesys-portal-add-e911).
Its separate [dynamic E911 guide](https://voxtelesys.com/tutorial/adding-emergency-geolocations-in-voxtelesys-portal)
requires provider enablement; it is outside this first fixed-location
inventory scope. Provider setup and any paid orders must be made by the
authorized account operator, not by this PBX preview.

The [FCC's MLTS order](https://docs.fcc.gov/public/attachments/FCC-19-76A1.pdf)
describes direct emergency dialing, notification and dispatchable-location
requirements. Review the applicable obligations, actual site address,
suite/floor/room information, callback reachability, on-site notification,
power/network failure and alternate service with a qualified operator and
carrier. A configured street address alone does not establish readiness.
Voxtelesys documents a provider-specific emergency test code in its
[VitalPBX guide](https://voxtelesys.com/tutorial/vitalpbx-add-emergency-numbers);
this PBX only flags the conflict if that code is already assigned as an
internal service. Confirm the actual permitted test method with support.
No automated or live emergency/test calls are part of this development.

## Local draft review

In the administrator's Emergency readiness page, create an inventory
template for the current saved revision and fill the fixed-location phone
assignments. Use opaque local references for location and the carrier case;
do not enter real street addresses, credentials, notification destinations
or other personal information. The screen sends the inventory to the local
admin API only, never saves it or contacts a carrier, then clears it on
leaving the page. The review endpoint is administrator-only and returns
no-store counts and issue codes without echoing evidence references.

For each fixed extension, select its existing Voxtelesys trunk, NANP
callback DID and intended directly routed internal callback extension. For
this conservative initial design the DID must match the existing trunk
caller ID, its exact inbound DID must route to one existing phone, and
that callback phone must not have draft DND or forwarding enabled. All
extensions sharing a callback number must identify the same fixed location,
trunk and callback extension. Nomadic endpoints, missing or stale operator
assertions, unknown extensions and revisions, and contradictory location
bindings are surfaced as gaps. The 30-day evidence review window is a
local planning policy, not a legal or provider requirement.

Even a fully populated and consistent inventory returns
`inventory-complete-unverified`, `emergency_dialing_enabled: false`,
`provider_verified: false` and `production_ready: false`. It cannot
generate or apply a dialplan or place any calls. The actual provider-approved
direct route, notification mechanism without delaying emergency dialing,
fixed and nomadic location lifecycle, callback handling, failure behavior,
and separately coordinated verification are release blockers.
