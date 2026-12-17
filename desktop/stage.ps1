# Stage the exact Windows x64 Electron runtime and the small local launcher.
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$stage = Join-Path $root 'stage'
$runtime = Join-Path $root 'node_modules\electron\dist'
if (Test-Path -LiteralPath $stage) { throw 'Stage exists. Move or remove only the previous generated desktop/stage after review.' }
if (-not (Test-Path -LiteralPath (Join-Path $runtime 'electron.exe') -PathType Leaf)) {
    # Electron 42+ installs the binary on demand rather than at npm postinstall.
    $download = Join-Path $root 'node_modules\electron\install.js'
    if (-not (Test-Path -LiteralPath $download -PathType Leaf)) { throw 'Run npm ci --ignore-scripts on Windows x64 first.' }
    & node $download
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath (Join-Path $runtime 'electron.exe') -PathType Leaf)) { throw 'Locked Electron Windows runtime download failed.' }
}
New-Item -ItemType Directory -Path $stage | Out-Null
Get-ChildItem -LiteralPath $runtime -Force | ForEach-Object {
    Copy-Item -LiteralPath $_.FullName -Destination $stage -Recurse -Force
}
Rename-Item -LiteralPath (Join-Path $stage 'electron.exe') -NewName 'PBX Desktop.exe'
$defaultApp = Join-Path $stage 'resources\default_app.asar'
if (Test-Path -LiteralPath $defaultApp) { Remove-Item -LiteralPath $defaultApp }
$app = Join-Path $stage 'resources\app'
if (Test-Path -LiteralPath $app) { throw 'Unexpected pre-existing Electron app payload.' }
New-Item -ItemType Directory -Path $app -Force | Out-Null
foreach ($name in @('main.cjs','policy.cjs','preload.cjs','launcher.html','launcher.js','launcher.css','package.json')) {
    Copy-Item -LiteralPath (Join-Path $root $name) -Destination $app
}
foreach ($name in @('LICENSE','LICENSES.chromium.html','PBX Desktop.exe','resources\app\main.cjs')) {
    if (-not (Test-Path -LiteralPath (Join-Path $stage $name) -PathType Leaf)) { throw "Staged Electron payload is incomplete: $name" }
}
Write-Host 'Windows Electron payload staged. No user installation performed.'
