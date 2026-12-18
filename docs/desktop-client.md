# Windows desktop client (private lab)

The independently packaged Electron client hosts the existing HTTPS PBX portal and foreground SIP.js/WebRTC phone. This is not an independent native SIP stack, always-on background phone, mobile app, or carrier client. The server must already have the private browser-phone overlay configured and a valid, trusted TLS certificate. See [browser phone](webphone.md) for its server prerequisites. Do not expose the PBX administration port to the public internet.

The user enters only the administrator-provided HTTPS origin (e.g. `https://pbx.example.net:8445`, using the actual private host and port). The application opens a fresh nonpersistent session, confines navigation to that origin, denies popups, cross-frame navigation, file downloads, camera/screen and unrelated permissions. Only main-frame microphone requests from the selected origin are permitted. The remote portal has no Node or local IPC bridge. The launcher does not retain the address or authentication credentials. Normal certificate validation is never disabled. The service's CSP and permissions still apply. Use the regular approved browser for admin file exports and imports.

## Build and verify

On an approved Windows development computer with current Node.js/npm, Python 3, and the trusted NSIS compiler installed separately and available on PATH:

```powershell
cd desktop
npm ci --ignore-scripts
npm test
npm run stage:win
py -3 make_installer.py
makensis installer.nsi
```

The staging script explicitly invokes the locally locked Electron download entrypoint when the runtime is missing (Electron 42 and newer download on demand rather than during npm install). The CI workflow stages the locked Windows x64 Electron runtime, compiles an unsigned installer using NSIS from the signed Ubuntu package repository, and verifies install/uninstall on a disposable Windows runner without launching the app. The legacy electron-builder tree was removed after its transitive dependency audit failed. The build uses an explicit bounded payload manifest, includes the original Electron and Chromium license notices, and verifies the Windows x64 executable header. The installer uses the separate per-user **PBX Desktop Lab** directory under LocalAppData, never requests administrative privileges, refuses an occupied directory or registered existing installation, and only removes known installed files. Uninstall an earlier direct lab build before installing another; the previous electron-builder installation has a separate directory and uninstall entry. Unowned files left in the new directory are preserved; move them elsewhere after review before reinstalling. The [direct package CI run](https://github.com/WSIQ838/PBX/actions/runs/50162043068) passed the staged runtime, NSIS build, checksum and disposable Windows install/uninstall verification, including retention of an unowned file. A package build and file installation check are not a signed release or runtime acceptance. Do not bypass your organization's trust policies; obtain production signing and security review before distributing. Dependencies are locked; refresh Electron continuously as security updates become available.

After the system build and deployment are approved: verify the launcher's invalid-origin rejection, trusted HTTPS login, rejection of invalid certificates, microphone permission, extension registration and two-way internal calls, closing and reconnecting to confirm no persistent sign-in. Closing the window ends the client; no background ring, tray or push notification guarantee. Use only the isolated lab and never a live emergency or carrier number for acceptance.

References: [Electron security](https://www.electronjs.org/docs/latest/tutorial/security/), [session permissions](https://www.electronjs.org/docs/latest/api/session), [NSIS manual](https://nsis.sourceforge.io/Docs/).

## Operator-managed Authenticode signing (release preparation)

The helper `desktop/sign-release.ps1` signs a **copy** of an already reviewed unsigned installer. It requires the exact SHA-256 of the CI artifact, explicitly selected valid Windows SDK SignTool, a trustworthy code-signing certificate with its available private key in the current user's personal certificate store, and an administrator-approved HTTPS RFC 3161 timestamp service. It does not fetch certificates, export keys, install anything, upload releases, or sign automatically in CI.

On the protected signing workstation, first compare the unsigned CI artifact against its reviewed SHA256SUMS.txt. Set these PowerShell variables locally: `$Installer` (full unsigned artifact path), `$ReviewedHash` (exact 64-character SHA-256), `$SignerThumbprint` (authorized 40-character Windows certificate thumbprint), `$SdkSignTool` (trusted SDK signtool.exe path), `$ApprovedTsa` (approved timestamp URL), and `$NewSignedFile` (new .exe path in protected storage).

```powershell
.\desktop\sign-release.ps1 -UnsignedInstaller $Installer `
  -ExpectedUnsignedSha256 $ReviewedHash -CertificateThumbprint $SignerThumbprint `
  -SignToolPath $SdkSignTool -TimestampServer $ApprovedTsa -SignedInstaller $NewSignedFile
```

The helper requires publisher trust, verifies the unsigned digest again on a staged copy, uses SHA-256 for the signature and timestamp, requires both SignTool verification and a valid timestamped Authenticode result under the selected certificate, then publishes a new local file without overwriting. Retain the input/output hash and signer thumbprints alongside source commit, CI run and review records. The [CI signing guard passed](https://github.com/WSIQ838/PBX/actions/runs/50201548364): it only parses the script and rejects a deliberately incorrect synthetic file digest; the release key and genuine signing path are not used in CI.

A signed outer installer does not certify the installed application, Electron payload, individual executable signatures, source code or runtime behavior. Production signing, timestamp/vendor interoperability, installing and launching the signed artifact on a separate Windows test machine and organizational release approval remain mandatory. Keep all private keys in the authorized hardware/signing system; never provide them through chat or GitHub. See [Microsoft SignTool reference](https://learn.microsoft.com/en-us/windows/win32/seccrypto/signtool).
