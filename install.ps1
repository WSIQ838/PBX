[CmdletBinding()]
param(
    [ValidatePattern('^[a-z0-9][a-z0-9_-]{0,62}$')][string]$Project='pbx',
    [ValidateRange(60,300)][int]$TimeoutSeconds=180,
    [switch]$FunctionsOnly
)
$ErrorActionPreference='Stop'
function Assert-PbxFreshProject([string]$Project,[string[]]$Containers,[string[]]$Volumes,[string[]]$Networks) {
    if ($Project -cnotmatch '^[a-z0-9][a-z0-9_-]{0,62}$') { throw 'Invalid project name.' }
    foreach ($group in @($Containers,$Volumes,$Networks)) {
        if (@($group | Where-Object { $_ -and $_.Trim() }).Count) {
            throw 'Existing PBX project resources detected. Fresh installer refuses to alter or overwrite any existing deployment. Follow the recovery or controlled upgrade guide.'
        }
    }
}
function Assert-PbxInstallConfig($Config,[string]$Project) {
    if ($Config.name -cne $Project) { throw 'Unexpected Compose project.' }
    $requiredServices=@('admin','asterisk')
    $requiredVolumes=@('state','generated','asterisk-data','asterisk-spool','cdr','telemetry','voice-preview')
    $services=@($Config.services.PSObject.Properties.Name)
    $volumes=@($Config.volumes.PSObject.Properties.Name)
    if ($services.Count -ne $requiredServices.Count -or $volumes.Count -ne $requiredVolumes.Count) { throw 'Unexpected base services or volumes.' }
    foreach ($name in $requiredServices) {
        if ($services -cnotcontains $name -or -not $Config.services.$name.build) { throw 'Unexpected service or build context.' }
    }
    foreach ($name in $requiredVolumes) {
        if ($volumes -cnotcontains $name -or $Config.volumes.$name.name -cne "${Project}_$name" -or $Config.volumes.$name.external) { throw 'Unexpected/externally managed volume.' }
    }
    if (@($Config.networks.PSObject.Properties.Name).Count -ne 1 -or $Config.networks.default.name -cne "${Project}_default" -or $Config.networks.default.external) { throw 'Unexpected/externally managed network.' }
}
if ($FunctionsOnly) { return }
if ($env:OS -ne 'Windows_NT') { throw 'Run on the Windows Docker Desktop host.' }
if ($env:COMPOSE_FILE -or $env:COMPOSE_PROJECT_NAME -or $env:COMPOSE_PROFILES -or $env:COMPOSE_ENV_FILES -or ($env:DOCKER_HOST -and $env:DOCKER_CONTEXT)) {
    throw 'Remove explicit Compose overrides or ambiguous Docker host/context before running the base installer.'
}
Push-Location $PSScriptRoot
try {
    foreach ($override in @('compose.override.yaml','compose.override.yml','docker-compose.override.yaml','docker-compose.override.yml')) {
        if (Test-Path -LiteralPath $override) { throw 'Implicit Compose override files are not supported by this base-only helper.' }
    }
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { throw 'Docker Desktop is required.' }
    $dockerHost=$env:DOCKER_HOST
    if (-not $dockerHost) {
        $contextArgs=@('context','inspect','--format','{{.Endpoints.docker.Host}}')
        if ($env:DOCKER_CONTEXT) { $contextArgs+=@($env:DOCKER_CONTEXT) }
        $dockerHost=& docker @contextArgs
        if ($LASTEXITCODE -ne 0) { throw 'Could not determine Docker context.' }
    }
    if ("$dockerHost" -notmatch '^npipe:/{4}\./pipe/[A-Za-z0-9_.-]+$') { throw 'Use the local Windows Docker Desktop named-pipe context.' }
    $engine=& docker info --format '{{.OSType}}'
    if ($LASTEXITCODE -ne 0 -or "$engine".Trim() -ne 'linux') { throw 'Start Docker Desktop in Linux container mode.' }
    & docker compose version
    if ($LASTEXITCODE -ne 0) { throw 'Docker Compose v2 is required.' }
    $labels="label=com.docker.compose.project=$Project"
    function Verify-EmptyProject {
        $containers=@(& docker ps -a -q --filter $labels)
        if ($LASTEXITCODE -ne 0) { throw 'Cannot inspect existing containers.' }
        $volumes=@(& docker volume ls -q --filter $labels)
        if ($LASTEXITCODE -ne 0) { throw 'Cannot inspect project volumes.' }
        $networks=@(& docker network ls --format '{{.Name}}' --filter $labels)
        if ($LASTEXITCODE -ne 0) { throw 'Cannot inspect project networks.' }
        # A resource with the expected name but no Compose label is still an
        # existing resource and may contain data belonging to another project.
        $allVolumes=@(& docker volume ls -q)
        if ($LASTEXITCODE -ne 0) { throw 'Cannot inspect volume name collisions.' }
        $expectedVolumes=@(@('state','generated','asterisk-data','asterisk-spool','cdr','telemetry','voice-preview') | ForEach-Object { "${Project}_$_" })
        $volumes+=@($allVolumes | Where-Object { $expectedVolumes -ccontains $_ })
        $allNetworks=@(& docker network ls --format '{{.Name}}')
        if ($LASTEXITCODE -ne 0) { throw 'Cannot inspect network name collisions.' }
        $networks+=@($allNetworks | Where-Object { $_ -ceq "${Project}_default" })
        Assert-PbxFreshProject $Project $containers $volumes $networks
    }
    Verify-EmptyProject
    if (Test-Path -LiteralPath '.env') {
        $item=Get-Item -LiteralPath '.env' -Force
        if ($item -isnot [IO.FileInfo] -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Existing environment must be a regular private file.' }
        if (Select-String -LiteralPath '.env' -Pattern '^\s*(COMPOSE_FILE|COMPOSE_PROJECT_NAME|COMPOSE_PROFILES|COMPOSE_ENV_FILES)\s*=' -Quiet) { throw 'Explicit Compose overrides are not supported.' }
    } else {
        $bytes=New-Object byte[] 32
        $rng=[System.Security.Cryptography.RandomNumberGenerator]::Create()
        try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
        $token=-join ($bytes | ForEach-Object { $_.ToString('x2') })
        $content=(Get-Content -LiteralPath '.env.example' -Raw).Replace('replace-with-random-secret',$token)
        $stream=[IO.File]::Open((Join-Path $PSScriptRoot '.env'),[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
        try {
            $data=[Text.Encoding]::UTF8.GetBytes($content)
            $stream.Write($data,0,$data.Length);$stream.Flush()
        } finally { $stream.Dispose() }
        Write-Host 'Created .env with a random local administration token. Keep this file private.'
    }
    $composeArgs=@('compose','--project-name',$Project,'--env-file','.env','-f','compose.yaml')
    $json=& docker @composeArgs config --format json
    if ($LASTEXITCODE -ne 0) { throw 'Compose configuration is invalid.' }
    $config=($json -join "`n") | ConvertFrom-Json
    Assert-PbxInstallConfig $config $Project
    & (Join-Path $PSScriptRoot 'preflight.ps1') -ProjectName $Project -EnvFile '.env'
    # Build alone does not create runtime project containers or volumes.
    & docker @composeArgs build admin asterisk
    if ($LASTEXITCODE -ne 0) { throw 'Build failed. No runtime project was started.' }
    Verify-EmptyProject
    $again=& docker @composeArgs config --format json
    if ($LASTEXITCODE -ne 0 -or ($again -join "`n") -cne ($json -join "`n")) { throw 'Resolved configuration changed during build. Review and retry.' }
    & (Join-Path $PSScriptRoot 'preflight.ps1') -ProjectName $Project -EnvFile '.env'
    & docker @composeArgs up -d --no-build --pull never --wait --wait-timeout $TimeoutSeconds admin asterisk
    if ($LASTEXITCODE -ne 0) { throw 'Startup failed. Inspect docker compose logs and preserve all resources. Do not rerun the fresh installer on a partially created project.' }
    & docker @composeArgs ps
    if ($LASTEXITCODE -ne 0) { throw 'Cannot inspect started project.' }
    $port=@($config.services.admin.ports | Where-Object { [string]$_.target -eq '8080' -and $_.protocol -eq 'tcp' })
    if ($port.Count -eq 1 -and $port[0].host_ip -eq '127.0.0.1') {
        Write-Host "PBX Console: http://127.0.0.1:$($port[0].published)"
    }
    Write-Host 'Read the token from .env privately. Complete acceptance before enabling carrier traffic.'
} finally { Pop-Location }
