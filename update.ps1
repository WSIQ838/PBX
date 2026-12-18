[CmdletBinding(SupportsShouldProcess=$true,ConfirmImpact='High')]
param(
    [Parameter(Mandatory=$true)][ValidatePattern('^[a-fA-F0-9]{40}$')][string]$ExpectedCommit,
    [ValidatePattern('^[a-z0-9][a-z0-9_-]{0,62}$')][string]$Project='pbx',
    [switch]$BackupVerified,
    [switch]$MaintenanceWindow,
    [ValidateRange(60,300)][int]$TimeoutSeconds=180,
    [switch]$FunctionsOnly
)
$ErrorActionPreference='Stop'
function Assert-PbxCleanRevision([string]$Actual,[string]$Expected,[string[]]$Changes) {
    if ($Actual.Trim() -ne $Expected -or @($Changes | Where-Object { $_ -and $_.Trim() }).Count -ne 0) {
        throw 'Checkout is not the reviewed exact commit and clean worktree. Review locally; no git pull or reset is performed.'
    }
}
function Assert-PbxIdle([string[]]$Output) {
    $report=$Output -join "`n"
    if ($report -notmatch '(?m)^\s*0 active channels\s*$' -or
        $report -notmatch '(?m)^\s*0 active calls\s*$') {
        throw 'Zero active calls and channels were not verified. No container recreation.'
    }
}
function Assert-PbxBaseProject([string[]]$Services,[string[]]$FileLabels) {
    if (@($Services).Count -ne 2 -or @($Services | Where-Object { $_ -eq 'admin' }).Count -ne 1 -or
        @($Services | Where-Object { $_ -eq 'asterisk' }).Count -ne 1) {
        throw 'This helper supports an existing two-container base deployment only.'
    }
    if (@($FileLabels).Count -ne 2 -or @($FileLabels | Where-Object { $_ -notmatch '(^|[\\/])compose\.yaml$' -or $_ -match ',' }).Count) {
        throw 'Compose overlays or an unknown existing configuration were detected. Follow the manual upgrade runbook.'
    }
}
if ($FunctionsOnly) { return }

if ($env:OS -ne 'Windows_NT') { throw 'Run on the Windows Docker Desktop host.' }
if (-not $BackupVerified -or -not $MaintenanceWindow) {
    throw 'Confirm a verified recoverable full backup, and an approved maintenance window with inbound/outbound calling stopped.'
}
Push-Location $PSScriptRoot
try {
    foreach ($command in @('git','docker')) {
        if (-not (Get-Command $command -ErrorAction SilentlyContinue)) { throw "Missing required command: $command" }
    }
    if (-not (Test-Path '.env' -PathType Leaf)) { throw 'Existing private .env is required. No settings will be created.' }
    if ($env:COMPOSE_FILE -or (Select-String -Path '.env' -Pattern '^\s*COMPOSE_FILE\s*=' -Quiet)) {
        throw 'Explicit Compose overrides are not supported by this base-only helper.'
    }
    $dockerHost=$env:DOCKER_HOST
    if (-not $dockerHost) {
        $dockerHost=& docker context inspect --format '{{.Endpoints.docker.Host}}'
        if ($LASTEXITCODE -ne 0) { throw 'Could not determine Docker context.' }
    }
    if ("$dockerHost" -notmatch '^npipe:') { throw 'Use the local Windows Docker Desktop named-pipe context.' }
    $engine=& docker info --format '{{.OSType}}'
    if ($LASTEXITCODE -ne 0 -or "$engine".Trim() -ne 'linux') { throw 'Docker Desktop Linux containers are required.' }
    $composeArgs=@('compose','--project-name',$Project,'--env-file','.env','-f','compose.yaml')
    function Verify-Checkout {
        $head=& git rev-parse HEAD
        if ($LASTEXITCODE -ne 0) { throw 'Cannot check repository revision.' }
        $changes=& git status --porcelain --untracked-files=all
        if ($LASTEXITCODE -ne 0) { throw 'Cannot check repository worktree.' }
        Assert-PbxCleanRevision "$head" $ExpectedCommit @($changes)
    }
    function Verify-Project {
        $services=& docker ps -a --filter "label=com.docker.compose.project=$Project" --format '{{.Label "com.docker.compose.service"}}'
        if ($LASTEXITCODE -ne 0) { throw 'Cannot enumerate existing project containers.' }
        $labels=& docker ps -a --filter "label=com.docker.compose.project=$Project" --format '{{.Label "com.docker.compose.project.config_files"}}'
        if ($LASTEXITCODE -ne 0) { throw 'Cannot verify project configuration.' }
        Assert-PbxBaseProject @($services) @($labels)
        & docker @composeArgs config --quiet
        if ($LASTEXITCODE -ne 0) { throw 'Compose configuration invalid.' }
        # The existing Windows preflight uses the default project. Refuse a
        # mismatching default rather than checking host ports for another PBX.
        $resolved = & docker compose config --format json
        if ($LASTEXITCODE -ne 0) { throw 'Cannot resolve default project for host preflight.' }
        $defaultConfig = ($resolved -join "`n") | ConvertFrom-Json
        if ($defaultConfig.name -ne $Project) { throw 'Default Compose project does not match the requested project.' }
        & (Join-Path $PSScriptRoot 'preflight.ps1')
    }
    function Verify-Idle {
        $count=& docker @composeArgs exec -T asterisk asterisk -rx 'core show channels count'
        if ($LASTEXITCODE -ne 0) { throw 'Cannot observe running engine. Inspect it before upgrading.' }
        Assert-PbxIdle @($count)
    }
    Verify-Checkout
    Verify-Project
    Verify-Idle
    $envHash=(Get-FileHash '.env' -Algorithm SHA256).Hash
    Write-Warning 'Existing calls could race the check. Keep ingress and calling stopped throughout the approved outage. The saved/generated draft is NOT automatically regenerated or applied by this helper.'
    if (-not $PSCmdlet.ShouldProcess("$Project reviewed commit $ExpectedCommit",'Build and recreate base admin and Asterisk containers while preserving named volumes')) { return }
    & docker @composeArgs build admin asterisk
    if ($LASTEXITCODE -ne 0) { throw 'Image build failed. Running containers were not recreated.' }
    Verify-Checkout
    Verify-Project
    Verify-Idle
    if ((Get-FileHash '.env' -Algorithm SHA256).Hash -ne $envHash) { throw 'Private environment changed during build. Recheck settings.' }
    & docker @composeArgs up -d --no-build --wait --wait-timeout $TimeoutSeconds admin asterisk
    if ($LASTEXITCODE -ne 0) { throw 'Upgrade did not become healthy. Inspect Compose logs and the recovery runbook; no automatic rollback or volume deletion occurs.' }
    & docker @composeArgs ps
    if ($LASTEXITCODE -ne 0) { throw 'Could not inspect the upgraded project.' }
    Write-Host 'Base containers reported ready. Verify application and engine state with health.ps1; review and explicitly generate/apply any intended draft.'
    Write-Host 'Do not resume traffic until approved acceptance checks pass.'
} finally { Pop-Location }
