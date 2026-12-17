<#
Read-only Windows host monitoring probe. No restarts, route changes, credentials,
caller identifiers or live network/provider tests. JSON output and exit status.
#>
[CmdletBinding()]
param(
    [ValidatePattern('^[a-z0-9][a-z0-9_-]{0,63}$')][string]$ProjectName='pbx',
    [string[]]$ComposeFile=@('compose.yaml'),
    [string]$EnvFile='.env',
    [ValidatePattern('^[a-z0-9][a-z0-9_-]{0,63}$')][string[]]$AdditionalService=@(),
    [switch]$AllowPendingDraft,
    [switch]$FunctionsOnly
)
$ErrorActionPreference='Stop'

function Read-PbxComposeRows([string[]]$Lines) {
    $raw=$Lines -join "`n"
    if ([string]::IsNullOrWhiteSpace($raw)) { return }
    if ($raw.TrimStart().StartsWith('[')) {
        $parsed=ConvertFrom-Json -InputObject $raw -ErrorAction Stop
        return @($parsed)
    }
    # Compose releases may emit newline-delimited objects rather than an array.
    foreach ($line in $Lines) {
        if (-not [string]::IsNullOrWhiteSpace($line)) {
            ConvertFrom-Json -InputObject $line -ErrorAction Stop
        }
    }
}

function Get-PbxServiceChecks($Rows,[string[]]$Expected) {
    foreach ($service in $Expected) {
        $found=@($Rows | Where-Object { $_.Service -ceq $service })
        $state='missing';$health='unknown';$ready=$false
        if ($found.Count -gt 1) { $state='ambiguous' }
        elseif ($found.Count -eq 1) {
            $r=$found[0]
            $state=if ($r.State -in @('running','exited','restarting','created','paused','dead','removing')) { [string]$r.State } else { 'unknown' }
            $health=if ($r.Health -in @('healthy','unhealthy','starting')) { [string]$r.Health } elseif ([string]::IsNullOrEmpty($r.Health)) { 'not-configured' } else { 'unknown' }
            $ready=$state -eq 'running' -and ($health -eq 'healthy' -or ($service -notin @('admin','asterisk') -and $health -eq 'not-configured'))
        }
        [pscustomobject]@{service=$service;state=$state;health=$health;ready=$ready}
    }
}

function Read-PbxChannelCounts([string[]]$Lines) {
    $raw=$Lines -join "`n"
    $channels=[regex]::Matches($raw,'(?m)^\s*([0-9]{1,10}) active channels\s*$')
    $calls=[regex]::Matches($raw,'(?m)^\s*([0-9]{1,10}) active calls\s*$')
    if ($channels.Count -ne 1 -or $calls.Count -ne 1) { throw 'Invalid channel count response.' }
    [pscustomobject]@{active_channels=[long]$channels[0].Groups[1].Value;active_calls=[long]$calls[0].Groups[1].Value}
}

function Read-PbxDeployment($Raw) {
    $known=@('startup-matched','draft-pending','restart-required','startup-unconfirmed','network-changed','not-generated','generated-unavailable','engine-waiting','engine-unavailable','engine-stale')
    if ($Raw.status -notin $known) { throw 'Invalid deployment response.' }
    $result=[ordered]@{status=[string]$Raw.status}
    foreach ($name in @('draft_revision','generated_revision','engine_revision')) {
        $value=$Raw.$name
        if ($null -eq $value) { $result[$name]=$null }
        elseif ($value -is [int] -or $value -is [long]) {
            if ($value -lt 0) { throw 'Invalid revision.' }
            $result[$name]=[long]$value
        }
        else { throw 'Invalid revision.' }
    }
    [pscustomobject]$result
}

if ($FunctionsOnly) { return }

$result=[ordered]@{
    timestamp_utc=[DateTime]::UtcNow.ToString('o')
    project=$ProjectName
    status='unavailable'
    services=@()
    deployment=$null
    counts=$null
    issues=@()
}
$exitCode=2
Push-Location $PSScriptRoot
try {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { throw 'Docker unavailable.' }
    $composeArgs=@('compose','--project-name',$ProjectName,'--env-file',$EnvFile)
    foreach ($file in $ComposeFile) { $composeArgs+=@('-f',$file) }
    $psOutput=& docker @composeArgs ps --all --format json 2>$null
    if ($LASTEXITCODE -ne 0) { throw 'Compose status unavailable.' }
    $rows=@(Read-PbxComposeRows $psOutput)
    $expected=@(@('admin','asterisk')+$AdditionalService | Select-Object -Unique)
    $result.services=@(Get-PbxServiceChecks $rows $expected)
    $result.issues=@($result.services | Where-Object { -not $_.ready } | ForEach-Object { 'service-not-ready:'+$_.service })
    if (@($result.services | Where-Object { $_.service -eq 'admin' -and $_.ready }).Count -eq 1) {
        try {
            $raw=& docker @composeArgs exec -T admin python /app/deployment_check.py 2>$null
            if ($LASTEXITCODE -ne 0) { throw 'Deployment check unavailable.' }
            $result.deployment=Read-PbxDeployment (($raw -join "`n") | ConvertFrom-Json)
            if ($result.deployment.status -ne 'startup-matched' -and -not ($AllowPendingDraft -and $result.deployment.status -eq 'draft-pending')) {
                $result.issues+=@('deployment:'+$result.deployment.status)
            }
        } catch { $result.issues+=@('deployment-check-unavailable') }
    }
    if (@($result.services | Where-Object { $_.service -eq 'asterisk' -and $_.ready }).Count -eq 1) {
        try {
            $counts=& docker @composeArgs exec -T asterisk asterisk -rx 'core show channels count' 2>$null
            if ($LASTEXITCODE -ne 0) { throw 'Channel count unavailable.' }
            $result.counts=Read-PbxChannelCounts $counts
        } catch { $result.issues+=@('channel-count-unavailable') }
    }
    if ($result.issues.Count) { $result.status='degraded';$exitCode=1 }
    else { $result.status='healthy';$exitCode=0 }
} catch {
    # Never print raw Docker errors or Compose configuration (may include secrets).
    $result.issues+=@('monitor-unavailable')
} finally { Pop-Location }
[pscustomobject]$result | ConvertTo-Json -Depth 6 -Compress
exit $exitCode
