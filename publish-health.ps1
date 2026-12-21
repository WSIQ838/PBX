<#
One-shot read-only readiness probe + atomic Prometheus textfile publication.
Run under the approved Docker-access monitoring identity; never installs a
task or collector, changes services, or prints raw probe/Docker errors.
Exit 0 healthy, 1 degraded, 2 unavailable (all published), 3 not published.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$OutputFile,
    [ValidatePattern('^[a-z0-9][a-z0-9_-]{0,63}$')][string]$ProjectName='pbx',
    [string[]]$ComposeFile=@('compose.yaml'),
    [string]$EnvFile='.env',
    [ValidatePattern('^[a-z0-9][a-z0-9_-]{0,63}$')][string[]]$AdditionalService=@(),
    [switch]$AllowPendingDraft,
    [string]$PythonExe='python'
)
$ErrorActionPreference='Stop'
$exitCode=3
$probeCode=$null
$published=$false
$stage='validate-scope'
try {
    if ($OutputFile -cnotmatch '^[A-Za-z]:[\\/].+\.prom$') { throw 'Select an absolute local .prom output path.' }
    if ($ComposeFile.Count -lt 1 -or $ComposeFile.Count -gt 16 -or $AdditionalService.Count -gt 62) { throw 'Invalid scope.' }
    $stage='resolve-python'
    $python=(Get-Command $PythonExe -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
    $probeArgs=@{
        ProjectName=$ProjectName;ComposeFile=$ComposeFile;EnvFile=$EnvFile
        AdditionalService=$AdditionalService;AllowPendingDraft=$AllowPendingDraft
    }
    $stage='probe'
    $raw=@(& (Join-Path $PSScriptRoot 'health.ps1') @probeArgs)
    $probeCode=$LASTEXITCODE
    if ($probeCode -notin @(0,1,2) -or $raw.Count -ne 1 -or $raw[0] -isnot [string] -or $raw[0].Length -gt 32768) {
        throw 'Probe did not return a bounded snapshot.'
    }
    $stage='publish'
    $expected=@('healthy','degraded','unavailable')[$probeCode]
    # Python validates the entire snapshot, expected project and status
    # before atomically replacing the operator-selected textfile.
    $stage='run-adapter'
    $null=$raw[0] | & $python (Join-Path $PSScriptRoot 'tools/health_metrics.py') $OutputFile --expected-project $ProjectName --expected-status $expected 2>$null
    if ($LASTEXITCODE -ne 0) { $stage='adapter-refused';throw 'Metric publication failed.' }
    $stage='complete'
    $published=$true
    $exitCode=$probeCode
} catch {
    # Preserve the previous textfile and never emit a raw exception/probe.
}
[pscustomobject]@{project=$ProjectName;published=$published;probe_exit=$probeCode;exit_code=$exitCode;stage=$stage} | ConvertTo-Json -Compress
exit $exitCode
