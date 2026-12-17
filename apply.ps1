[CmdletBinding(SupportsShouldProcess=$true,ConfirmImpact='High')]
param(
    [Parameter(Mandatory=$true)][ValidateRange(0,2147483647)][int]$ExpectedRevision,
    [string]$ProjectName='pbx',
    [string[]]$ComposeFile=@('compose.yaml'),
    [string]$EnvFile='.env',
    [ValidateRange(30,300)][int]$TimeoutSeconds=120
)
$ErrorActionPreference='Stop'
Push-Location $PSScriptRoot
try {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { throw 'Docker Desktop is required.' }
    $composeArgs=@('compose','--project-name',$ProjectName,'--env-file',$EnvFile)
    foreach ($file in $ComposeFile) { $composeArgs+=@('-f',$file) }
    function Read-Deployment {
        $output=& docker @composeArgs exec -T admin python /app/deployment_check.py
        if ($LASTEXITCODE -ne 0) { throw 'Could not read deployment state. Ensure the updated admin container is running.' }
        try { return (($output -join "`n") | ConvertFrom-Json) }
        catch { throw 'Unexpected deployment status response.' }
    }
    function Assert-Expected($State) {
        if ($null -eq $State.draft_revision -or $null -eq $State.generated_revision -or
            $State.draft_revision -ne $ExpectedRevision -or $State.generated_revision -ne $ExpectedRevision -or
            $State.snapshot -notmatch '^revision-[A-Za-z0-9_-]{1,80}$' -or $State.status -eq 'network-changed') {
            throw 'The intended current draft is not generated for this deployment. Review and regenerate before applying.'
        }
    }
    $initial=Read-Deployment
    Assert-Expected $initial
    if ($initial.status -eq 'startup-matched') {
        Write-Host "Revision $ExpectedRevision already matches the engine startup identity. No restart performed."
        return
    }
    # Do not try to recover a broken or stopped engine automatically: explicit CLI diagnostics are required.
    if ($initial.status -notin @('restart-required','startup-unconfirmed')) {
        throw "Engine status '$($initial.status)' is not suitable for a controlled restart. Inspect the engine first."
    }
    Write-Warning 'A restart disconnects calls. Use an approved maintenance window with ingress/calls stopped. The active-channel check cannot prevent new calls racing the restart.'
    if (-not $PSCmdlet.ShouldProcess("$ProjectName Asterisk (revision $ExpectedRevision)",'Restart and verify startup snapshot')) { return }
    $current=Read-Deployment
    Assert-Expected $current
    if ($current.snapshot -ne $initial.snapshot) { throw 'Snapshot changed since confirmation. Review and rerun.' }
    $counts=& docker @composeArgs exec -T asterisk asterisk -rx 'core show channels count'
    if ($LASTEXITCODE -ne 0 -or ($counts -join "`n") -notmatch '(?m)^\s*0 active channels\s*$' -or
        ($counts -join "`n") -notmatch '(?m)^\s*0 active calls\s*$') {
        throw 'Cannot verify zero active channels and calls. No restart performed.'
    }
    $current=Read-Deployment
    Assert-Expected $current
    if ($current.snapshot -ne $initial.snapshot) { throw 'Snapshot changed before restart. No restart performed.' }
    & docker @composeArgs restart asterisk
    if ($LASTEXITCODE -ne 0) { throw 'Engine restart failed. Inspect Docker Compose logs; no rollback attempted.' }
    $deadline=[DateTime]::UtcNow.AddSeconds($TimeoutSeconds)
    do {
        Start-Sleep -Seconds 3
        $state=Read-Deployment
        if ($state.snapshot -ne $initial.snapshot) { throw 'A new snapshot appeared during apply. Inspect the engine; no rollback attempted.' }
        if ($state.status -eq 'startup-matched' -and $state.engine_revision -eq $ExpectedRevision) {
            Write-Host "Engine startup identity matches revision $ExpectedRevision."
            Write-Host 'Verify endpoints, routes, audio and service behavior separately; this is not full call acceptance.'
            return
        }
    } while ([DateTime]::UtcNow -lt $deadline)
    throw 'Restart completed but expected startup identity was not confirmed before timeout. Inspect engine logs and status; no rollback attempted.'
} finally { Pop-Location }
