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

The checked-in evidence gate requires the report to identify the exact built image, expected Debian/Alpine OS, nonempty detected OS package inventory, valid vulnerability rows and a nonempty CycloneDX SBOM. A reported end-of-life OS, missing or malformed data, scan or advisory download error, or any HIGH/CRITICAL finding (including unfixed findings) fails the corresponding job. No vulnerability suppression or automated forced upgrades are configured. Lower-severity reports still require review. The initial image scan result is pending; do not treat an implemented workflow as a clean scan.

The backend final image copies runtime Python modules and explicit static assets, generates icons, and imports only the built phone bundle and its license notice from the build stage. Build contexts exclude common local caches, generated bundles, logs, key/certificate and backup file patterns. Do not put secrets in source or Docker build contexts regardless of ignore patterns.

Scan results identify a specific build, not all future rebuilds: base tags and transitive package resolution may change. Generate and review evidence again for the exact release images, and preserve their digests in the release process. This does not replace dedicated source, full supply-chain, browser/Electron binary, installer, license, network or operational review. References: [Trivy v0.77.0 release](https://github.com/aquasecurity/trivy/releases/tag/v0.77.0), [Trivy image scan CLI](https://trivy.dev/docs/latest/guide/references/configuration/cli/trivy_image/), [CycloneDX SBOM generation](https://trivy.dev/docs/latest/guide/supply-chain/sbom/).

## Release checklist

- [ ] Review all dependency findings at the exact release commit, create a build-specific SBOM and scan container/OS images, packaged Electron and Asterisk.
- [ ] Review the third-party component licenses, notices, redistribution obligations and project license before public binary distribution. No project license is selected by this document.
- [ ] Inspect actual deployment network exposure, firewall, certificates/renewal, credential storage, access roles, audit integrity, backup retention and recovery.
- [ ] Sign and verify Windows installers; verify hashes and installation on intended Windows targets.
- [ ] Complete service and provider acceptance in an isolated environment before moving real DIDs or enabling outbound carrier routing; verify approved emergency calling separately with qualified provider and local administrators.
- [ ] Confirm production monitoring, incident response, data retention and rollback procedures.
