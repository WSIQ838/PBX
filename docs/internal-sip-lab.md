# Disposable internal SIP and RTP protocol validation

The dedicated **PBX internal SIP and RTP lab** GitHub Actions workflow starts a fresh, uniquely named Linux Docker Compose project with exactly two synthetic extensions with separate random disposable credentials. No carrier trunks, inbound DIDs, outbound permissions or physical phone are configured. The fixture refuses execution outside the designated CI environment and private bridge. It is not a deployed PBX diagnostic and must not be run against a live server.

The test performs:

- SIP REGISTER challenge and authenticated registration.
- SIP INVITE digest challenge and authenticated call to the built-in internal `*43` echo application; ACK and BYE.
- Synthetic PCMU RTP packets containing no human speech; verify that multiple exact encoded audio payloads return on the negotiated private media port.
- A separate direct internal call from synthetic 101 to 102, both digest-registered independently: second agent returns provisional/final response, verifies ACK and BYE, and each side matches a distinct synthetic PCMU payload stream. Both registrations are removed. Validated in the extended lab run below.
- Registration removal and complete disposal of the temporary CI project and fixture credentials.

Initial [CI run 50163879214](https://github.com/WSIQ838/PBX/actions/runs/50163879214) passed: successful authenticated extension registration, exactly 60 matching synthetic PCMU payloads returned through Asterisk, orderly call termination and registration removal.

Extended [CI run 50199121102](https://github.com/WSIQ838/PBX/actions/runs/50199121102) passed at source revision `870c936362`: the echo returned 60 matching payloads and the separate direct call returned 100 matching PCMU payloads to each side, followed by successful deregistration of both extensions.

This checks actual SIP signaling/authentication, RTP loopback and two-way internal media forwarding, beyond configuration inspection alone. Both agents are synthetic, not physical phones. It does not test Windows Docker Desktop NAT, SIP TLS/SDES-SRTP, WebRTC, physical phones, emergency calling, provider interoperability, production call quality, external connectivity or physical audio devices. No operational carrier resources are used.

References: [Asterisk Echo](https://docs.asterisk.org/Latest_API/API_Documentation/Dialplan_Applications/Echo/), [RFC 3261](https://www.rfc-editor.org/rfc/rfc3261).

## Expanded synthetic services

The disposable fixture also configures a one-member ring group and an opt-in
recorded internal dial code with a synthetic non-speech notice (not a real
recording-consent message). It exercises two-way synthetic RTP on both routes,
checks that neither call appears in direct-call administration, and verifies
that a completed native MixMonitor WAV appears in the authenticated recording
mirror while normal and group calls remain unrecorded. No user audio, external
trunk, actual telephone number, emergency service or carrier is contacted.
The [initial expanded lab](https://github.com/WSIQ838/PBX/actions/runs/50221985843) passed the ring-group two-way RTP test; its recorded-call exact-byte test failed on one stream containing the PCMU negative-zero code, which can be normalized by the signed-linear recording hook. The [corrected fixture](https://github.com/WSIQ838/PBX/actions/runs/50222430420) passed native recording, group, direct-call RTP and verified disconnect checks, avoiding that ambiguous encoding while still requiring matching samples in both directions.
The full notice/consent, real-phone media and hardware acceptance checklist
remains separate.
