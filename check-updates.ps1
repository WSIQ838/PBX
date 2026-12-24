# Checks GitHub for new commits on main. Changes nothing without a typed YES.
# Installation goes through update.ps1 and keeps all of its safety checks.
[CmdletBinding()]
param()
$ErrorActionPreference='Stop'
function Invoke-Git {
    $output=& git @args
    if ($LASTEXITCODE -ne 0) { throw "git $($args -join ' ') failed." }
    return $output
}
function Confirm-Yes([string]$Question) { return (Read-Host "$Question Type YES to continue") -ceq 'YES' }

Push-Location $PSScriptRoot
try {
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) { throw 'Git is required.' }
    if ("$(Invoke-Git rev-parse --abbrev-ref HEAD)" -cne 'main') { throw 'Switch to the main branch first.' }
    if (@(Invoke-Git status --porcelain --untracked-files=all).Count) { throw 'This folder has local changes. Nothing was changed.' }
    Invoke-Git fetch origin main | Out-Null
    $new=@(Invoke-Git log --oneline HEAD..origin/main)
    if ($new.Count) {
        Write-Host "$($new.Count) new commit(s) on GitHub:"
        $new | ForEach-Object { Write-Host "  $_" }
        Write-Host 'Check that their tests passed on GitHub before installing.'
        if (-not (Confirm-Yes 'Download them?')) { return }
        Invoke-Git merge --ff-only origin/main | Out-Null
        Write-Host 'Downloaded. The running PBX has not changed yet.'
    } else {
        Write-Host 'No new commits to download.'
    }
    if (-not (Confirm-Yes 'Install the downloaded version now? Calls will be interrupted.')) { return }
    if (-not (Confirm-Yes 'Have you restore-tested a full backup and stopped all calling?')) { return }
    $commit="$(Invoke-Git rev-parse HEAD)".Trim()
    $backup=Read-Host 'Full path of the .pbxvolume backup'
    $hash=Read-Host 'Its SHA-256'
    $options=@{ExpectedCommit=$commit;BackupVerified=$true;MaintenanceWindow=$true;BackupArchive=$backup;BackupArchiveSHA256=$hash}
    & (Join-Path $PSScriptRoot 'update.ps1') @options -WhatIf
    $plan=Read-Host 'Review the plan above, then paste the upgrade plan SHA-256 (blank cancels)'
    if (-not $plan) { return }
    & (Join-Path $PSScriptRoot 'update.ps1') @options -ReviewedPlanSHA256 $plan
} catch {
    Write-Host "Stopped: $($_.Exception.Message)" -ForegroundColor Red
} finally { Pop-Location }
