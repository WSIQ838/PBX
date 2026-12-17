# Disposable internal SIP and RTP protocol validation

The dedicated **PBX internal SIP and RTP lab** GitHub Actions workflow starts a fresh, uniquely named Linux Docker Compose project with exactly one synthetic extension and a random disposable credential. No carrier trunks, inbound DIDs, outbound permissions or physical phone are configured. The fixture refuses execution outside the designated CI environment and private bridge. It is not a deployed PBX diagnostic and must not be run against a live server.

The test performs:

- SIP REGISTER challenge and authenticated registration.
- SIP INVITE digest challenge and authenticated call to the built-in internal `*43` echo application; ACK and BYE.
- Synthetic PCMU RTP packets containing no human speech; verify that multiple exact encoded audio payloads return on the negotiated private media port.
- Registration removal and complete disposal of the temporary CI project and fixture credentials.

Initial [CI run 50163879214](https://github.com/WSIQ838/PBX/actions/runs/50163879214) passed: successful authenticated extension registration, exactly 60 matching synthetic PCMU payloads returned through Asterisk, orderly call termination and registration removal.

This checks one internal endpoint's actual SIP signaling/authentication and RTP loopback, beyond configuration inspection alone. It does not test Windows Docker Desktop NAT, SIP TLS/SDES-SRTP, WebRTC, two distinct phones, emergency calling, provider interoperability, production call quality, external connectivity or physical audio devices. No operational carrier resources are used.

References: [Asterisk Echo](https://docs.asterisk.org/Latest_API/API_Documentation/Dialplan_Applications/Echo/), [RFC 3261](https://www.rfc-editor.org/rfc/rfc3261).
