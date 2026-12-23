[CmdletBinding(SupportsShouldProcess=$true,ConfirmImpact='High')]
param(
    [Parameter(Mandatory=$true)][ValidatePattern('^[a-fA-F0-9]{40}$')][string]$ExpectedCommit,
    [ValidatePattern('^[a-z0-9][a-z0-9_-]{0,62}$')][string]$Project='pbx',
    [switch]$BackupVerified,
    [string]$BackupArchive,
    [ValidatePattern('^[a-fA-F0-9]{64}$')][string]$BackupArchiveSHA256,
    [ValidatePattern('^[a-fA-F0-9]{64}$')][string]$ReviewedPlanSHA256,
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
# Exact base v0.2 layout only. Refuse older/foreign/overlay volume layouts
# rather than interpreting or remapping data automatically.
function Assert-PbxUpgradeMounts([string]$Service,[string]$Project,$Mounts) {
    $layouts=@{
        admin=@{'/state'='state|True';'/generated'='generated|True';'/cdr'='cdr|False';'/telemetry'='telemetry|False';'/voice'='voice-preview|False'}
        asterisk=@{'/var/lib/pbx-config'='generated|False';'/var/lib/asterisk'='asterisk-data|True';'/var/spool/asterisk'='asterisk-spool|True';'/var/log/asterisk/cdr-csv'='cdr|True';'/telemetry'='telemetry|True';'/voice'='voice-preview|True'}
    }
    $expected=$layouts[$Service]
    if (-not $expected -or @($Mounts).Count -ne $expected.Count) { throw 'Unknown existing volume layout; use the reviewed manual migration procedure.' }
    $seen=@{}
    foreach ($mount in $Mounts) {
        $target=[string]$mount.Destination
        if (@($expected.Keys | Where-Object { $_ -ceq $target }).Count -ne 1 -or $seen.ContainsKey($target)) { throw 'Unexpected/duplicate existing mount.' }
        $name,$writable=$expected[$target].Split('|')
        if ($mount.Type -cne 'volume' -or $mount.Driver -cne 'local' -or $mount.Name -cne "${Project}_$name" -or
            $mount.RW -isnot [bool] -or $mount.RW.ToString() -cne $writable) { throw 'Existing named volume or access mode does not match base layout.' }
        $seen[$target]=$true
    }
}
function Get-PbxTextDigest([string]$Text) {
    $algorithm=[Security.Cryptography.SHA256]::Create()
    try { return (-join ($algorithm.ComputeHash([Text.Encoding]::UTF8.GetBytes($Text)) | ForEach-Object { $_.ToString('x2') })) }
    finally { $algorithm.Dispose() }
}
function Read-PbxUpgradeArchive([string]$Path,[string]$ExpectedHash) {
    if (-not $Path -or $ExpectedHash -notmatch '^[a-fA-F0-9]{64}$') { throw 'A verified offline .pbxvolume archive and its reviewed SHA-256 are required.' }
    $file=Get-Item -LiteralPath $Path -Force
    if ($file -isnot [IO.FileInfo] -or $file.Extension -cne '.pbxvolume' -or $file.FullName -notmatch '^[A-Za-z]:\\') { throw 'Use a local fixed-drive .pbxvolume file.' }
    $drive=[IO.DriveInfo]::new($file.FullName.Substring(0,3))
    if ($drive.DriveType -ne [IO.DriveType]::Fixed) { throw 'Use a local fixed-drive .pbxvolume file.' }
    $parent=$file.Directory
    if ($file.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Archive links/reparse points are refused.' }
    while ($parent) {
        if ($parent.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Archive parent links/reparse points are refused.' }
        $parent=$parent.Parent
    }
    $stream=[IO.File]::Open($file.FullName,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
    $algorithm=[Security.Cryptography.SHA256]::Create()
    try {
        if ($stream.Length -le 55 -or $stream.Length -gt 50GB) { throw 'Archive size invalid.' }
        $header=New-Object byte[] 11
        if ($stream.Read($header,0,11) -ne 11 -or [Text.Encoding]::ASCII.GetString($header,0,10) -cne 'PBXVOLUMES' -or $header[10] -ne 1) { throw 'Not a supported PBX volume archive.' }
        $stream.Position=0
        $hash=-join ($algorithm.ComputeHash($stream) | ForEach-Object { $_.ToString('x2') })
        if ($hash -ne $ExpectedHash) { throw 'Backup archive bytes do not match the independently reviewed digest.' }
        return $hash
    } finally { $algorithm.Dispose(); $stream.Dispose() }
}
function Get-PbxPlanDigest([string]$Commit,[string]$Project,[string]$EnvironmentDigest,[string]$ResolvedDigest,[string]$ArchiveDigest,[string[]]$Rows) {
    if ($Commit -notmatch '^[a-fA-F0-9]{40}$' -or $Project -cnotmatch '^[a-z0-9][a-z0-9_-]{0,62}$' -or
        @($Rows).Count -ne 2 -or (@($Rows | Where-Object { $_ -notmatch '^(admin|asterisk)\|[a-f0-9]{64}\|sha256:[a-f0-9]{64}\|[0-9TZ:.+-]+$' })).Count) {
        throw 'Invalid upgrade plan evidence.'
    }
    foreach ($digest in @($EnvironmentDigest,$ResolvedDigest,$ArchiveDigest)) {
        if ($digest -notmatch '^[a-fA-F0-9]{64}$') { throw 'Invalid upgrade plan digest input.' }
    }
    if (@($Rows | Where-Object { $_ -like 'admin|*' }).Count -ne 1 -or @($Rows | Where-Object { $_ -like 'asterisk|*' }).Count -ne 1) { throw 'Expected two distinct service identities.' }
    return (Get-PbxTextDigest ((@('pbx-upgrade-plan-v1',$Commit.ToLowerInvariant(),$Project,$EnvironmentDigest.ToLowerInvariant(),$ResolvedDigest.ToLowerInvariant(),$ArchiveDigest.ToLowerInvariant()) + @($Rows | Sort-Object)) -join "`n"))
}

if ($FunctionsOnly) { return }

if ($env:OS -ne 'Windows_NT') { throw 'Run on the Windows Docker Desktop host.' }
if (-not $BackupVerified -or -not $MaintenanceWindow) {
    throw 'Confirm a verified recoverable full backup, and an approved maintenance window with inbound/outbound calling stopped.'
}
if (-not $BackupArchive -or -not $BackupArchiveSHA256) { throw 'Supply the verified offline volume archive and reviewed SHA-256.' }
if (-not $WhatIfPreference -and -not $ReviewedPlanSHA256) { throw 'Run -WhatIf first, review the printed plan, then supply -ReviewedPlanSHA256.' }
$BackupArchive=(Get-Item -LiteralPath $BackupArchive -Force).FullName
$archiveHash=Read-PbxUpgradeArchive $BackupArchive $BackupArchiveSHA256
Push-Location $PSScriptRoot
try {
    foreach ($override in @('compose.override.yaml','compose.override.yml','docker-compose.override.yaml','docker-compose.override.yml')) {
        if (Test-Path -LiteralPath $override) { throw 'Implicit Compose override files are not supported by this base-only helper.' }
    }
    foreach ($command in @('git','docker')) {
        if (-not (Get-Command $command -ErrorAction SilentlyContinue)) { throw "Missing required command: $command" }
    }
    if (-not (Test-Path -LiteralPath '.env' -PathType Leaf)) { throw 'Existing private .env is required. No settings will be created.' }
    if ((Get-Item -LiteralPath '.env' -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Existing environment must be a regular private file.' }
    if ($env:COMPOSE_FILE -or $env:COMPOSE_PROFILES -or $env:COMPOSE_ENV_FILES -or (Select-String -LiteralPath '.env' -Pattern '^\s*(COMPOSE_FILE|COMPOSE_PROFILES|COMPOSE_ENV_FILES)\s*=' -Quiet)) {
        throw 'Explicit Compose overrides are not supported by this base-only helper.'
    }
    if ($env:DOCKER_HOST -and $env:DOCKER_CONTEXT) { throw 'Ambiguous Docker host and context overrides.' }
    $dockerHost=$env:DOCKER_HOST
    if (-not $dockerHost) {
        $contextArgs=@('context','inspect','--format','{{.Endpoints.docker.Host}}')
        if ($env:DOCKER_CONTEXT) { $contextArgs+=@($env:DOCKER_CONTEXT) }
        $dockerHost=& docker @contextArgs
        if ($LASTEXITCODE -ne 0) { throw 'Could not determine Docker context.' }
    }
    if ("$dockerHost" -notmatch '^npipe:/{4}\./pipe/[A-Za-z0-9_.-]+$') { throw 'Use the local Windows Docker Desktop named-pipe context.' }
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
    function Read-ExistingProject {
        $ids=@(& docker ps -a --no-trunc --filter "label=com.docker.compose.project=$Project" --format '{{.ID}}')
        if ($LASTEXITCODE -ne 0 -or $ids.Count -ne 2) { throw 'Cannot verify exact existing containers.' }
        foreach ($id in $ids) {
            if ($id -cnotmatch '^[a-f0-9]{64}$') { throw 'Unexpected container identity.' }
            $observed=& docker inspect --format '{{.Id}}|{{.Image}}|{{.State.Running}}|{{.State.Health.Status}}|{{.State.StartedAt}}|{{index .Config.Labels "com.docker.compose.service"}}|{{json .Mounts}}' $id
            if ($LASTEXITCODE -ne 0 -or $observed -isnot [string]) { throw 'Cannot inspect existing container identity.' }
            $parts=$observed.Split('|',7)
            if ($parts.Count -ne 7 -or $parts[0] -cne $id -or $parts[1] -cnotmatch '^sha256:[a-f0-9]{64}$' -or
                $parts[2] -cne 'true' -or $parts[3] -cne 'healthy' -or $parts[4] -cnotmatch '^[0-9TZ:.+-]+$' -or
                $parts[5] -cnotmatch '^(admin|asterisk)$') { throw 'Container identity or readiness changed.' }
            $mounts=ConvertFrom-Json -InputObject $parts[6]
            Assert-PbxUpgradeMounts $parts[5] $Project @($mounts)
            "$($parts[5])|$id|$($parts[1])|$($parts[4])"
        }
    }
    function Read-UpgradePlan([string]$BackupHash) {
        $resolvedJson=& docker @composeArgs config --format json
        if ($LASTEXITCODE -ne 0 -or -not $resolvedJson) { throw 'Cannot bind resolved Compose configuration.' }
        $resolvedDigest=Get-PbxTextDigest ($resolvedJson -join "`n")
        $envHash=(Get-FileHash -LiteralPath '.env' -Algorithm SHA256).Hash
        $rows=@(Read-ExistingProject)
        [pscustomobject]@{ Digest=(Get-PbxPlanDigest $ExpectedCommit $Project $envHash $resolvedDigest $BackupHash $rows); Rows=$rows }
    }
    Verify-Checkout
    Verify-Project
    Verify-Idle
    $plan=Read-UpgradePlan $archiveHash
    Write-Host "Reviewed commit: $ExpectedCommit"
    Write-Host "Project: $Project"
    foreach ($row in $plan.Rows) { Write-Host "Existing service and image: $row" }
    Write-Host "Verified archive SHA-256: $archiveHash"
    Write-Host "Upgrade plan SHA-256: $($plan.Digest)"
    if ($ReviewedPlanSHA256 -and $plan.Digest -ne $ReviewedPlanSHA256) { throw 'Upgrade plan changed. Run -WhatIf and review again.' }
    Write-Warning 'Existing calls could race the check. Keep ingress and calling stopped throughout the approved outage. The saved/generated draft is NOT automatically regenerated or applied by this helper.'
    if (-not $PSCmdlet.ShouldProcess("$Project reviewed commit $ExpectedCommit",'Build and recreate base admin and Asterisk containers while preserving named volumes')) { return }
    & docker @composeArgs build admin asterisk
    if ($LASTEXITCODE -ne 0) { throw 'Image build failed. Running containers were not recreated.' }
    $afterArchive=Read-PbxUpgradeArchive $BackupArchive $BackupArchiveSHA256
    Verify-Checkout
    Verify-Project
    Verify-Idle
    $afterPlan=Read-UpgradePlan $afterArchive
    if ($afterPlan.Digest -ne $plan.Digest) { throw 'Reviewed project, environment, backup or running container changed during build. No recreation.' }
    # Capture both locally built immutable image IDs before recreation and
    # verify the running images afterward. The operator still needs actual
    # backup restore evidence and must keep all traffic fenced.
    $images=@{}
    foreach ($service in @('admin','asterisk')) {
        $image=& docker image inspect --format '{{.Id}}' "${Project}-$service"
        if ($LASTEXITCODE -ne 0 -or $image -isnot [string] -or $image -cnotmatch '^sha256:[a-f0-9]{64}$') { throw 'Cannot verify both built image identities.' }
        $images[$service]=$image
    }
    Verify-Idle
    & docker @composeArgs up -d --no-build --pull never --wait --wait-timeout $TimeoutSeconds admin asterisk
    if ($LASTEXITCODE -ne 0) { throw 'Upgrade did not become healthy. Inspect Compose logs and the recovery runbook; no automatic rollback or volume deletion occurs.' }
    $actual=@(Read-ExistingProject)
    if ($actual.Count -ne 2 -or @($actual | Where-Object { $_ -like 'admin|*' }).Count -ne 1 -or @($actual | Where-Object { $_ -like 'asterisk|*' }).Count -ne 1) { throw 'Post-upgrade container evidence incomplete. Keep traffic blocked.' }
    foreach ($row in $actual) {
        $service,$id,$image,$started=$row.Split('|',4)
        if ($images[$service] -cne $image) { throw 'Unexpected image after upgrade. Keep traffic blocked and inspect manually.' }
    }
    & docker @composeArgs ps
    if ($LASTEXITCODE -ne 0) { throw 'Could not inspect the upgraded project.' }
    Write-Host 'Base containers reported ready. Verify application and engine state with health.ps1; review and explicitly generate/apply any intended draft.'
    Write-Host 'Do not resume traffic until approved acceptance checks pass.'
} finally { Pop-Location }
