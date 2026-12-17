$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    throw 'Docker Desktop is required. Install it from the official Docker website and start Linux containers.'
}
$engine = docker info --format '{{.OSType}}'
if ($LASTEXITCODE -ne 0 -or $engine.Trim() -ne 'linux') {
    throw 'Start Docker Desktop in Linux container mode before running this installer.'
}
docker compose version
if ($LASTEXITCODE -ne 0) { throw 'Docker Compose v2 is required.' }
if (-not (Test-Path '.env')) {
    $bytes = New-Object byte[] 32
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    $token = -join ($bytes | ForEach-Object { $_.ToString('x2') })
    $content = (Get-Content '.env.example' -Raw).Replace('replace-with-random-secret', $token)
    [System.IO.File]::WriteAllText((Join-Path (Get-Location) '.env'), $content, (New-Object System.Text.UTF8Encoding($false)))
    Write-Host 'Created .env with a random local administration token. Keep this file private.'
}
& (Join-Path $PSScriptRoot 'preflight.ps1')
docker compose config --quiet
if ($LASTEXITCODE -ne 0) { throw 'Compose configuration is invalid.' }
docker compose up -d --build
if ($LASTEXITCODE -ne 0) { throw 'Build or startup failed. Run docker compose logs for details.' }
docker compose ps
$settings = Get-Content '.env' | Where-Object { $_ -match '^PBX_ADMIN_PORT=' }
$port = if ($settings) { ($settings | Select-Object -First 1).Split('=',2)[1] } else { '8085' }
Write-Host "PBX Console: http://127.0.0.1:$port"
Write-Host 'Read the token from .env privately. Check container health before using the console.'
