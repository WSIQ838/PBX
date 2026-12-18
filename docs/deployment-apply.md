# Generate, stage and confirm an engine restart

There are three distinct states: the saved draft, the generated snapshot and the running engine's startup snapshot. Every generate publishes a new unique snapshot directory even if the saved revision number is unchanged. The engine stages the selected snapshot into its own private runtime directory at its next start. Static Asterisk includes, generated greeting paths, voicemail email/mirror policy and recording notices read that private copy, not the moving draft symlink. This prevents a later generation or pruning of old shared snapshots from changing those running assets. Queue and voicemail action workers remain intentionally disabled when the generated identity no longer matches their startup identity.

In the administrator UI, **Deployment → Running snapshot** reports the draft/generated/engine revision and compares the exact generated identity against a fresh engine startup report. A startup match does not prove Asterisk loaded every route successfully or that calls, registrations, audio, or external provider behavior are correct.

## Optional Windows apply helper

After building the updated images in an isolated project, saving the intended draft and generating it, schedule an approved maintenance window. Stop incoming traffic and keep users off the system; the active-call check cannot prevent a new channel appearing during a restart.

```powershell
# Substitute the displayed draft revision. Inspect the plan without restarting.
.\apply.ps1 -ExpectedRevision 12 -WhatIf
# After the maintenance window is approved:
.\apply.ps1 -ExpectedRevision 12
```

For an optional overlay/private lab, specify exactly the same project, environment file and ordered Compose files used to start it, for example:

```powershell
.\apply.ps1 -ExpectedRevision 12 -ProjectName pbx-lab -EnvFile .env.lab -ComposeFile compose.yaml,compose.webrtc.yaml
```

The helper verifies saved and generated revision, network settings and snapshot identity, requests explicit PowerShell confirmation, checks Asterisk reports zero active channels and calls, rechecks the snapshot, restarts only Asterisk and waits for the expected startup identity. It does not generate a different draft, automatically roll back, drain calls, stop external services, or perform live calls. Refusal or timeout requires operator inspection; no restart is performed if the preconditions fail. A successful match does not replace the endpoint/route/media acceptance checklist.

The helper uses a read-only diagnostic inside the admin container, not a Docker socket mounted into the app or a public management API. Windows parser CI and disposable Linux engine integration validate these components, but a real Windows upgrade and apply exercise is still required.
