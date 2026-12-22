param(
    [Parameter(Mandatory=$true)][ValidateSet('backup','restore')][string]$Mode,
    [Parameter(Mandatory=$true)][ValidatePattern('^[a-z0-9][a-z0-9_-]*$')][string]$Project,
    [Parameter(Mandatory=$true)][string]$Directory,
    [Parameter(Mandatory=$true)][ValidatePattern('^[A-Za-z0-9_.-]{1,100}\.pbxvolume$')][string]$Archive,
    [switch]$ConfirmOffline,
    [switch]$IncludeInbox,
    [switch]$IncludePostgresCdr
)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if (-not $ConfirmOffline) { throw 'Review docs/volume-recovery.md and rerun with -ConfirmOffline only after verifying the source is stopped or target is fresh.' }
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { throw 'Docker Desktop is required.' }
$volumes = @('state','generated','asterisk-data','asterisk-spool','cdr','telemetry','voice-preview')
if ($IncludeInbox) { $volumes += 'inbound-messages' }
if ($IncludePostgresCdr) { $volumes += 'cdr-postgres-data' }
foreach ($name in $volumes) {
    $volume = "${Project}_${name}"
    $existing = docker volume ls -q --filter "name=^${volume}$"
    if ($LASTEXITCODE -ne 0) { throw 'Could not inspect Docker volumes.' }
    if ($Mode -eq 'backup') {
        if ($existing -notcontains $volume) { throw "Required source volume not found: $volume" }
        $active = docker ps -q --filter "volume=$volume"
        if ($LASTEXITCODE -ne 0 -or $active) { throw "Source volume has a running container: $volume. Stop the PBX in an approved maintenance window." }
    } elseif ($existing -contains $volume) { throw "Restore target already has volume $volume. Choose a new project." }
}
if ($Mode -eq 'restore') {
    if ($Project -eq 'pbx') { throw 'Restore to a new project, not the default production project.' }
    $containers = docker ps -aq --filter "label=com.docker.compose.project=$Project"
    if ($LASTEXITCODE -ne 0 -or $containers) { throw 'Restore target project already has containers.' }
}
$path = (Resolve-Path -LiteralPath $Directory).Path
if (-not (Test-Path -LiteralPath $path -PathType Container)) { throw 'Archive directory must exist.' }
if ($Mode -eq 'backup' -and (Test-Path -LiteralPath (Join-Path $path $Archive))) { throw 'Archive already exists; choose a new name.' }
if ($Mode -eq 'restore' -and -not (Test-Path -LiteralPath (Join-Path $path $Archive) -PathType Leaf)) { throw 'Archive does not exist.' }
$previous = $env:PBX_RECOVERY_DIR
try {
    $env:PBX_RECOVERY_DIR = $path
    $composeArgs = @('compose','-p',$Project,'-f','compose.recovery.yaml')
    if ($Mode -eq 'restore') { $composeArgs += @('-f','compose.recovery-restore.yaml') }
    $scopeArgs = @()
    if ($IncludeInbox) {
        if ($Mode -eq 'restore') { $composeArgs += @('-f','compose.recovery-inbox-restore.yaml') }
        else { $composeArgs += @('-f','compose.recovery-inbox.yaml') }
        $scopeArgs += '--include-inbox'
    }
    if ($IncludePostgresCdr) {
        $composeArgs += @('-f','compose.recovery-postgres.yaml')
        if ($Mode -eq 'restore') { $composeArgs += @('-f','compose.recovery-postgres-restore.yaml') }
        $scopeArgs += '--include-postgres-cdr'
        & docker @composeArgs build recovery cdr-check
        if ($LASTEXITCODE -ne 0) { throw 'Could not build isolated recovery/check helpers.' }
        if ($Mode -eq 'backup') {
            foreach ($name in $volumes) {
                $active = docker ps -q --filter "volume=${Project}_${name}"
                if ($LASTEXITCODE -ne 0 -or $active) { throw 'A source volume became active; refusing PostgreSQL backup.' }
            }
            $digest = & docker @composeArgs run --rm -T --no-deps cdr-check
            if ($LASTEXITCODE -ne 0 -or $digest -isnot [string] -or $digest -cnotmatch '^[a-f0-9]{64}$') { throw 'PostgreSQL cluster is not cleanly shut down or check failed.' }
            $scopeArgs += @('--expected-pg-control-sha256',$digest)
        }
        & docker @composeArgs run --rm --no-deps recovery $Mode $Archive @scopeArgs
    } else {
        & docker @composeArgs run --rm --no-deps --build recovery $Mode $Archive @scopeArgs
    }
    if ($LASTEXITCODE -ne 0) { throw 'Recovery helper failed; do not start a partially restored project.' }
    if ($IncludePostgresCdr -and $Mode -eq 'restore') {
        $digest = & docker @composeArgs run --rm -T --no-deps cdr-check
        if ($LASTEXITCODE -ne 0 -or $digest -isnot [string] -or $digest -cnotmatch '^[a-f0-9]{64}$') { throw 'Restored PostgreSQL cluster did not pass native offline check. Do not start this project.' }
    }
    Write-Host "Completed $Mode. Original services were not started, stopped or modified by this script."
} finally { $env:PBX_RECOVERY_DIR = $previous }
