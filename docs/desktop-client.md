# Windows desktop client (private lab)

The independently packaged Electron client hosts the existing HTTPS PBX portal and foreground SIP.js/WebRTC phone. This is not an independent native SIP stack, always-on background phone, mobile app, or carrier client. The server must already have the private browser-phone overlay configured and a valid, trusted TLS certificate. See [browser phone](webphone.md) for its server prerequisites. Do not expose the PBX administration port to the public internet.

The user enters only the administrator-provided HTTPS origin (e.g. `https://pbx.example.net:8445`, using the actual private host and port). The application opens a fresh nonpersistent session, confines navigation to that origin, denies popups, cross-frame navigation, file downloads, camera/screen and unrelated permissions. Only main-frame microphone requests from the selected origin are permitted. The remote portal has no Node or local IPC bridge. The launcher does not retain the address or authentication credentials. Normal certificate validation is never disabled. The service's CSP and permissions still apply. Use the regular approved browser for admin file exports and imports.

## Build and verify

On an approved Windows development computer with current Node.js and npm:

```powershell
cd desktop
npm ci
npm test
npm run dist:win
```

The Windows CI workflow builds an x64 unsigned NSIS installer and a SHA-256 manifest as temporary workflow artifacts. A build is not a signed release or runtime acceptance. Do not bypass your organization's trust policies; obtain production signing and security review before distributing. Dependencies are locked; refresh Electron continuously as security updates become available.

After the system build and deployment are approved: verify the launcher's invalid-origin rejection, trusted HTTPS login, rejection of invalid certificates, microphone permission, extension registration and two-way internal calls, closing and reconnecting to confirm no persistent sign-in. Closing the window ends the client; no background ring, tray or push notification guarantee. Use only the isolated lab and never a live emergency or carrier number for acceptance.

References: [Electron security](https://www.electronjs.org/docs/latest/tutorial/security/), [session permissions](https://www.electronjs.org/docs/latest/api/session), [electron-builder NSIS](https://www.electron.build/nsis.html).
