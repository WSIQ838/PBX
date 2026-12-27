# Dependency checks and release security

The separate **PBX dependency audit** GitHub Actions workflow checks the backend Python requirements (resolved transitive packages using pinned pip-audit) and the browser and desktop npm lockfiles (including build dependencies and the Electron runtime). It runs on PRs, pushes to the release branch, manual requests and weekly after merging to the default branch. It does not require telephony credentials, create a PBX, place calls or automatically update packages.

* Python audit: fail on reported known vulnerabilities or skipped/unresolvable dependency checks using strict mode.
* npm audit: report all available findings; moderate, high or critical findings fail the job. Audit both runtime and build dependencies; Electron is listed as a development dependency because it is packaged into the desktop executable.
* JSON audit artifacts are retained in Actions for 14 days. Missing reports or failed registry/advisory requests leave the check unresolved; neither is proof of safety.
* Never use automatic forced upgrades. Review the actual advisory, applicability, fixes and compatibility, upgrade the specific dependency, regenerate its lockfile when relevant, and rerun the complete build and regression tests. Document any consciously accepted residual risk; do not silently suppress findings.

These scans consult public package vulnerability services, not the user's internal PBX configuration. They do **not** scan the Alpine operating system packages, Asterisk itself, firmware, installer signatures, network policy or custom PBX source. Python direct requirements are pinned but transitive packages are resolved at build time, so the result is not an immutable image-level SBOM. A separate image scan described below now provides build-specific OS and runtime package evidence; custom source, firmware, network policy, toolchain and production acceptance reviews remain required.

Useful references: [PyPA pip-audit](https://github.com/pypa/pip-audit), [npm audit](https://docs.npmjs.com/cli/audit.html/).

## First scan — December 17, 2026

[Run 50159924319](https://github.com/WSIQ838/PBX/actions/runs/50159924319) passed the Python and browser phone jobs; the desktop locked dependency audit failed with 12 moderate and 1 high affected package (including tar and several packaging-tool transitive dependencies). The [desktop JSON report](https://github.com/WSIQ838/PBX/actions/runs/50159924319/artifacts/17165077687) is available while its artifact is retained. That legacy builder installer remains lab-only and must not be published as a production release. The next revision removes electron-builder entirely, regenerates the npm lockfile offline from the existing locked Electron tree and compiles the installer directly with NSIS supplied by the signed Ubuntu runner package repository. The [replacement dependency scan](https://github.com/WSIQ838/PBX/actions/runs/50161718873) passed all three jobs. The [replacement package workflow](https://github.com/WSIQ838/PBX/actions/runs/50162043068) also passed the direct NSIS build, checksum and disposable Windows install/uninstall verification. It remains an unsigned lab deliverable, not a production release. NSIS and runtime binary security remain part of the separate OS/toolchain review. The audit did not establish that the running application's specific code path is vulnerable; it did identify packaging dependencies requiring remediation. Do not apply npm's suggested blanket major-version change without compatibility and package provenance review.

## Container image SBOM and advisory gate

The separate **PBX container image security** workflow builds the Linux/amd64 final backend runtime (used by admin and optional inbox) and the Asterisk runtime independently on disposable CI runners. It pulls the configured base tags and never runs the PBX, publishes image contents, mounts production volumes, or uses carrier credentials. It records the exact Docker image ID and source commit and saves each image temporarily to a local archive. A SHA-256-pinned Trivy 0.77.0 Linux binary from the immutable upstream GitHub release scans that archive; it generates CycloneDX inventory plus all-severity OS/library vulnerability JSON and scanner version/DB metadata. Only these reports and identity files are retained for 14 days. No image archive is uploaded.

The checked-in evidence gate requires the report to identify the exact built image, expected Debian/Alpine OS, nonempty detected OS package inventory, valid vulnerability rows and a nonempty CycloneDX SBOM. A reported end-of-life OS, missing or malformed data, scan or advisory download error, or any HIGH/CRITICAL finding (including unfixed findings) fails the corresponding job. No vulnerability suppression or automated forced upgrades are configured. Lower-severity reports still require review. The [initial image scan](https://github.com/WSIQ838/PBX/actions/runs/50196895594) produced both reports and failed the severity gate, as intended. The backend Debian 13.8 image reported 60 HIGH, 93 MEDIUM, 90 LOW, 21 UNKNOWN and zero CRITICAL rows; Asterisk Alpine 3.24.4 reported 10 HIGH, 14 MEDIUM, 10 LOW and zero CRITICAL rows. These are advisory/package rows and may repeat one CVE across packages. [Backend report](https://github.com/WSIQ838/PBX/actions/runs/50196895594/artifacts/17183280203); [Asterisk report](https://github.com/WSIQ838/PBX/actions/runs/50196895594/artifacts/17183031117) (available during artifact retention). Direct inspection identified fixed-version high rows for Debian libc, OpenSSL, zstd, passwd/login.defs and Alpine BusyBox/OpenSSL. Multiple Debian system package findings lack a listed fixed version; no exception has been accepted. Distro-supported updates and repeat scans are required before release.

### Runtime remediation candidate

Rather than suppressing unfixed Debian system-package findings or manually removing essential OS packages, the next lab revision changes the final backend from Debian slim to the official Python 3.12/Alpine 3.24 image, which aligns its runtime OS family with the Asterisk engine. Both final images update installed packages using the configured signed Alpine 3.24 repositories, without adding edge/testing packages or third-party repositories. Python requirements remain pinned and installation is restricted to binary wheels; CA roots and IANA timezone data are explicitly installed. The numeric 10001 user/group, service ports, configuration, SQLite and volume paths are unchanged. The Node build stage is unchanged and is not included as a final runtime image. The [replacement image scan 50197494998](https://github.com/WSIQ838/PBX/actions/runs/50197494998) passed: backend 5 MEDIUM, 1 LOW, zero HIGH/CRITICAL; Asterisk zero advisory rows. No exceptions or ignored unfixed findings were used. Inspection of the replacement backend report ([artifact](https://github.com/WSIQ838/PBX/actions/runs/50197494998/artifacts/17182772537)) identifies all six remaining rows as pip 25.0.1; the highest listed fixed version is 26.2.0. The next revision installs pip 26.2.2 with the exact [PyPI published wheel SHA-256](https://pypi.org/project/pip/26.2.2/) before resolving remaining runtime requirements. The [next scan](https://github.com/WSIQ838/PBX/actions/runs/50197887468) removed the old pip findings but detected five HIGH, two MEDIUM and one LOW rows in pip-vendored msgpack, setuptools and urllib3; the [artifact](https://github.com/WSIQ838/PBX/actions/runs/50197887468/artifacts/17183595211) identifies these packages as SBOM-derived from the pip layer. The backend does not install packages at runtime. The following revision validates the resolved dependencies with pip check, uninstalls pip and removes its bundled ensurepip bootstrap before final runtime assembly; a build-time assertion verifies both modules are absent. This is removal of unused executable code, not a report exception. The [build-tool-free image re-scan 50198169186](https://github.com/WSIQ838/PBX/actions/runs/50198169186) passed both jobs with **zero rows at every severity**, including UNKNOWN, in both final images. No exclusions were applied. This is evidence for those exact built runtime images and advisory database, not a guarantee against undiscovered vulnerabilities. Full Docker/musl/Python regression remains necessary; the prior Debian image remains recorded as blocked. The original inbox fixture failed its shell write-permission check with the replacement runtime; the revised fixture tests the mount flags and verifies a real attempted exclusive write is rejected by the kernel with EROFS instead. [Corrected inbox CI passed](https://github.com/WSIQ838/PBX/actions/runs/50198169103). This is a lab OS migration, not an applied upgrade on an existing Windows host. [Official Python image tags](https://github.com/docker-library/official-images/blob/master/library/python).

The backend final image copies runtime Python modules and explicit static assets, generates icons, and imports only the built phone bundle and its license notice from the build stage. Build contexts exclude common local caches, generated bundles, logs, key/certificate and backup file patterns. Do not put secrets in source or Docker build contexts regardless of ignore patterns.

Scan results identify a specific build, not all future rebuilds: base tags and transitive package resolution may change. Generate and review evidence again for the exact release images, and preserve their digests in the release process. This does not replace dedicated source, full supply-chain, browser/Electron binary, installer, license, network or operational review. References: [Trivy v0.77.0 release](https://github.com/aquasecurity/trivy/releases/tag/v0.77.0), [Trivy image scan CLI](https://trivy.dev/docs/latest/guide/references/configuration/cli/trivy_image/), [CycloneDX SBOM generation](https://trivy.dev/docs/latest/guide/supply-chain/sbom/).

## Release checklist

- [ ] Review all dependency findings at the exact release commit, create a build-specific SBOM and scan container/OS images, packaged Electron and Asterisk.
- [ ] Review the third-party component licenses, notices, redistribution obligations and project license before public binary distribution. No project license is selected by this document. The admin image includes eSpeak NG (Alpine package, GPL-3.0-or-later); review its license, source and notices and all related redistribution obligations before publishing a binary/image.
- [ ] Inspect actual deployment network exposure, firewall, certificates/renewal, credential storage, access roles, audit integrity, backup retention and recovery. The optional [signed audit checkpoint](audit-checkpoints.md) is a manual evidence measure, not a continuously anchored log.
- [ ] Sign and verify Windows installers; verify hashes and installation on intended Windows targets.
- [ ] Complete service and provider acceptance in an isolated environment before moving real DIDs or enabling outbound carrier routing; verify approved emergency calling separately with qualified provider and local administrators.
- [ ] Confirm production monitoring, incident response, data retention and rollback procedures.

### Declared third-party license evidence

Image-security jobs now generate `reports/licenses.json` from each exact
CycloneDX SBOM, and dependency audit jobs generate `license-inventory.json`
from the respective npm lockfile. The reports enumerate package name/version,
declared license expressions or names, and missing-license counts. They are
review evidence only: the scanner may omit metadata, lockfiles include
development dependencies, declarations may be wrong or incomplete, and the
report does not retrieve license texts or analyze distribution obligations.
The source repository's own license has not been selected by this workflow.
Before distributing the PBX, an authorized owner and reviewer must determine
the project license, review exact components and build tools (including the
Asterisk and hold-audio packages, eSpeak NG, Python runtime and libraries,
Electron, SIP.js and installer toolchain), collect required notices/license
texts/source offers where applicable, and approve the exact release artifact.
No automatic license allowlist, forced relicensing or redistribution claim is
made. The local lockfile inventories currently contain 29 webphone rows
(including the project record) with declared metadata and 14 desktop rows
(including the project) with one missing declaration. These counts do not
establish compatibility or the exact packaged contents.

## Offline v1.0 release evidence gate

The full-system v1.0 release is deliberately blocked until the evidence for
**all** requested feature areas and real target acceptance is complete. Use
the Linux-only `tools/release_gate.py` utility with a local owner-only
directory. It does not query GitHub, perform provider tests, sign artifacts,
install a PBX, publish binaries, create a version tag or deploy anything.

Create a deliberately incomplete manifest template for the independently
selected 40-character release commit:

```sh
umask 077
python tools/release_gate.py --commit REVIEWED_RELEASE_COMMIT --print-template > release.json
```

Keep the template outside the source checkout. It begins with every gate
pending and every file digest missing. Populate the exact byte count and
SHA-256 for the eight named artifacts (both OCI image archives and SBOMs,
Windows desktop, signed Android and iOS distributions, complete docs).
Provide separate redacted `<gate>.evidence.json` files recording actual
acceptance results for each of the sixteen required areas. The machine
gate requires an explicit passed status and exact file digest for each.
The release reviewer must inspect actual evidence, validate the claimed
results, artifact signatures, exact image-specific advisory results and
license obligations; arbitrary JSON is not proof of a test.

The `workflows.json` must list the release commit and each of the 23 required workflows (including the mixed encrypted browser, carrier and desk lab). The source test compares this exact list to the checked-in workflow names, preventing an omitted new workflow from silently weakening the gate. Include each workflow
exactly once. Each check record has `name`, `head_sha`, numeric `run_id`,
`status` and `conclusion`; all must be bound to the release commit and be
completed successfully, including workflows not normally triggered by
path filters. The fixed inventory describes the current repository; expand
it whenever a new release-relevant workflow is added. The reviewer must
fetch and check actual GitHub run metadata/logs and artifact identity
independently. A signed stale or fabricated inventory does not establish
live CI validity.

The independently approved release reviewer signs the **exact release.json
bytes** using a protected Ed25519 signing key under the organization's
signing process. The verification directory contains the resulting raw
64-byte detached signature as `release.sig` and the raw 32-byte public key
as `reviewer.pub` (no private key). Independently pin the SHA-256 of that
public key, not a digest supplied by the manifest itself. Use regular,
owner-only files without links; the verifier never follows evidence
symlinks or writes to the directory.

```sh
python tools/release_gate.py --directory /protected/release-evidence \
  --commit REVIEWED_RELEASE_COMMIT --reviewer-key-sha256 INDEPENDENT_KEY_DIGEST
```

A successful result means the configured evidence inventory, byte digests,
scope, key pin, signature and stated exact-head checks agree. It does not
prove the assertions true or authorize publishing. Missing, pending, failed
or wrong-head evidence, changed files, untrusted keys or incomplete
artifacts refuse the release gate. No release evidence is fabricated in CI;
tests use separate synthetic files and throwaway signing keys. Actual
Windows Docker, physical phone/media, Voxtelesys, E911 and integrations,
HA/DR, mobile background ringing, production security and licensing
acceptance remain separate mandatory gates.
