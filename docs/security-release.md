# Dependency checks and release security

The separate **PBX dependency audit** GitHub Actions workflow checks the backend Python requirements (resolved transitive packages using pinned pip-audit) and the browser and desktop npm lockfiles (including build dependencies and the Electron runtime). It runs on PRs, pushes to the release branch, manual requests and weekly after merging to the default branch. It does not require telephony credentials, create a PBX, place calls or automatically update packages.

* Python audit: fail on reported known vulnerabilities or skipped/unresolvable dependency checks using strict mode.
* npm audit: report all available findings; moderate, high or critical findings fail the job. Audit both runtime and build dependencies; Electron is listed as a development dependency because it is packaged into the desktop executable.
* JSON audit artifacts are retained in Actions for 14 days. Missing reports or failed registry/advisory requests leave the check unresolved; neither is proof of safety.
* Never use automatic forced upgrades. Review the actual advisory, applicability, fixes and compatibility, upgrade the specific dependency, regenerate its lockfile when relevant, and rerun the complete build and regression tests. Document any consciously accepted residual risk; do not silently suppress findings.

These scans consult public package vulnerability services, not the user's internal PBX configuration. They do **not** scan the Alpine operating system packages, Asterisk itself, firmware, installer signatures, network policy or custom PBX source. Python direct requirements are pinned but transitive packages are resolved at build time, so the result is not an immutable image-level SBOM. Those reviews and production acceptance remain required.

Useful references: [PyPA pip-audit](https://github.com/pypa/pip-audit), [npm audit](https://docs.npmjs.com/cli/audit.html/).

## First scan — December 17, 2026

[Run 50159924319](https://github.com/WSIQ838/PBX/actions/runs/50159924319) passed the Python and browser phone jobs; the desktop locked dependency audit failed with 12 moderate and 1 high affected package (including tar and several packaging-tool transitive dependencies). The [desktop JSON report](https://github.com/WSIQ838/PBX/actions/runs/50159924319/artifacts/17165077687) is available while its artifact is retained. That legacy builder installer remains lab-only and must not be published as a production release. The next revision removes electron-builder entirely, regenerates the npm lockfile offline from the existing locked Electron tree and compiles the installer directly with NSIS supplied by the signed Ubuntu runner package repository. The [replacement dependency scan](https://github.com/WSIQ838/PBX/actions/runs/50161718873) passed all three jobs. The [replacement package workflow](https://github.com/WSIQ838/PBX/actions/runs/50162043068) also passed the direct NSIS build, checksum and disposable Windows install/uninstall verification. It remains an unsigned lab deliverable, not a production release. NSIS and runtime binary security remain part of the separate OS/toolchain review. The audit did not establish that the running application's specific code path is vulnerable; it did identify packaging dependencies requiring remediation. Do not apply npm's suggested blanket major-version change without compatibility and package provenance review.

## Release checklist

- [ ] Review all dependency findings at the exact release commit, create a build-specific SBOM and scan container/OS images, packaged Electron and Asterisk.
- [ ] Review the third-party component licenses, notices, redistribution obligations and project license before public binary distribution. No project license is selected by this document.
- [ ] Inspect actual deployment network exposure, firewall, certificates/renewal, credential storage, access roles, audit integrity, backup retention and recovery.
- [ ] Sign and verify Windows installers; verify hashes and installation on intended Windows targets.
- [ ] Complete service and provider acceptance in an isolated environment before moving real DIDs or enabling outbound carrier routing; verify approved emergency calling separately with qualified provider and local administrators.
- [ ] Confirm production monitoring, incident response, data retention and rollback procedures.
