[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][ValidatePattern('^[a-fA-F0-9]{40}$')][string]$ExpectedCommit,
    [ValidatePattern('^[a-z0-9][a-z0-9_-]{0,62}$')][string]$Project='pbx',
    [Parameter(Mandatory=$true)][string]$Directory,
    [Parameter(Mandatory=$true)][string]$PassphraseFile,
    [ValidateRange(0,90)][int]$Retain=0,
    [switch]$ConfirmOffline,
    [switch]$IncludeInbox,
    [switch]$IncludePostgresCdr,
    [switch]$FunctionsOnly
)
$ErrorActionPreference='Stop'

function Assert-RecoveryVolume([string]$ProjectName,[string]$VolumeName,[string]$Labels,[string[]]$Active) {
    if ($Labels.Trim() -cne "$ProjectName|$VolumeName") {
        throw 'Source volume is missing the expected Compose project and volume labels.'
    }
    if (@($Active | Where-Object { $_ -and $_.Trim() }).Count) {
        throw 'Source volume is attached to a running container. Scheduled backup refused; no services stopped.'
    }
}
function Assert-RecoveryPaths([string]$Repo,[string]$ArchiveDir,[string]$Secret) {
    $root=[IO.Path]::GetFullPath($Repo).TrimEnd('\')+'\'
    $output=[IO.Path]::GetFullPath($ArchiveDir).TrimEnd('\')+'\'
    $secretPath=[IO.Path]::GetFullPath($Secret)
    if ($output -notmatch '^[A-Za-z]:\\' -or $secretPath -notmatch '^[A-Za-z]:\\') {
        throw 'Use a local Windows drive for the protected archive directory and separate passphrase file.'
    }
    if ($output.StartsWith($root,[StringComparison]::OrdinalIgnoreCase) -or
        $root.StartsWith($output,[StringComparison]::OrdinalIgnoreCase) -or
        $secretPath.StartsWith($root,[StringComparison]::OrdinalIgnoreCase) -or
        $secretPath.StartsWith($output,[StringComparison]::OrdinalIgnoreCase)) {
        throw 'Keep the archive directory and passphrase outside the source repository, and the passphrase outside the archive directory.'
    }
}
if ($FunctionsOnly) { return }
if ($env:OS -ne 'Windows_NT') { throw 'Use Windows Docker Desktop with Linux containers.' }
if (-not $ConfirmOffline -or $Retain -eq 1) { throw 'An approved stopped-PBX maintenance window and retention 0 or 2–90 are required.' }

Push-Location $PSScriptRoot
$oldDir=$env:PBX_RECOVERY_DIR
$oldSecret=$env:PBX_RECOVERY_SECRET_FILE
try {
    foreach ($command in @('git','docker')) {
        if (-not (Get-Command $command -ErrorAction SilentlyContinue)) { throw "Missing required command: $command" }
    }
    $dockerHost=$env:DOCKER_HOST
    if (-not $dockerHost) {
        $dockerHost=& docker context inspect --format '{{.Endpoints.docker.Host}}'
        if ($LASTEXITCODE -ne 0) { throw 'Could not determine Docker context.' }
    }
    if ("$dockerHost" -notmatch '^npipe:') { throw 'A local Windows Docker Desktop named-pipe context is required.' }
    $archiveItem=Get-Item -LiteralPath $Directory
    $secretItem=Get-Item -LiteralPath $PassphraseFile
    if (-not $archiveItem.PSIsContainer -or $secretItem.PSIsContainer -or $secretItem.Length -lt 18 -or $secretItem.Length -gt 1024 -or
        ($archiveItem.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        ($secretItem.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'Provide an existing protected archive directory and a separate regular passphrase file, no reparse points.'
    }
    Assert-RecoveryPaths $PSScriptRoot $archiveItem.FullName $secretItem.FullName
    $env:PBX_RECOVERY_DIR=$archiveItem.FullName
    $env:PBX_RECOVERY_SECRET_FILE=$secretItem.FullName
    $composeArgs=@('compose','-p',$Project,'-f','compose.recovery.yaml','-f','compose.recovery-scheduled.yaml')
    $volumes=@('state','generated','asterisk-data','asterisk-spool','cdr','telemetry','voice-preview')
    $scopeArgs=@()
    if ($IncludeInbox) {
        $volumes += 'inbound-messages'
        $composeArgs += @('-f','compose.recovery-inbox.yaml')
        $scopeArgs += '--include-inbox'
    }
    $buildServices=@('recovery')
    if ($IncludePostgresCdr) {
        $volumes += 'cdr-postgres-data'
        $composeArgs += @('-f','compose.recovery-postgres.yaml')
        $scopeArgs += '--include-postgres-cdr'
        $buildServices += 'cdr-check'
    }
    function Verify-RecoveryCheckout {
        $actual=& git rev-parse HEAD
        if ($LASTEXITCODE -ne 0 -or "$actual".Trim() -ne $ExpectedCommit) { throw 'Use the exact reviewed checkout. No source changes made.' }
        $changes=& git status --porcelain --untracked-files=all
        if ($LASTEXITCODE -ne 0 -or $changes) { throw 'Use a clean reviewed source checkout.' }
    }
    function Verify-OfflineVolumes {
        foreach ($name in $volumes) {
            $volume="${Project}_${name}"
            $labels=& docker volume inspect --format '{{ index .Labels "com.docker.compose.project" }}|{{ index .Labels "com.docker.compose.volume" }}' $volume
            if ($LASTEXITCODE -ne 0) { throw "Could not inspect source volume $name." }
            $active=& docker ps -q --filter "volume=$volume"
            if ($LASTEXITCODE -ne 0) { throw 'Could not verify offline volumes.' }
            Assert-RecoveryVolume $Project $name "$labels" @($active)
        }
    }
    Verify-RecoveryCheckout
    Verify-OfflineVolumes
    & docker @composeArgs build @buildServices
    if ($LASTEXITCODE -ne 0) { throw 'Recovery image build failed.' }
    Verify-RecoveryCheckout
    Verify-OfflineVolumes
    if ($IncludePostgresCdr) {
        $digest = & docker @composeArgs run --rm -T --no-deps cdr-check
        if ($LASTEXITCODE -ne 0 -or $digest -isnot [string] -or $digest -cnotmatch '^[a-f0-9]{64}$') { throw 'PostgreSQL cluster is not cleanly shut down or check failed.' }
        $scopeArgs += @('--expected-pg-control-sha256',$digest)
        Verify-RecoveryCheckout
        Verify-OfflineVolumes
    }
    # Compose run has --build, not --no-build. The reviewed image was built above.
    & docker @composeArgs run --rm -T --no-deps recovery $Project ([string]$Retain) @scopeArgs
    if ($LASTEXITCODE -ne 0) { throw 'Scheduled volume archive failed. Source containers were not modified.' }
    Write-Host 'Encrypted offline archive created and authenticated. No services started or stopped. A separate restore drill remains required.'
} finally {
    $env:PBX_RECOVERY_DIR=$oldDir
    $env:PBX_RECOVERY_SECRET_FILE=$oldSecret
    Pop-Location
}
