$ErrorActionPreference='Stop'
# Copy the authentic publisher and metric adapter into a disposable directory.
# Its local probe is replaced exclusively in that temporary fixture; no Docker.
$root=Join-Path ([IO.Path]::GetTempPath()) ('pbx-health-'+[guid]::NewGuid())
try {
    New-Item -ItemType Directory $root,(Join-Path $root 'tools') | Out-Null
    Copy-Item (Join-Path $PSScriptRoot '../publish-health.ps1') $root
    Copy-Item (Join-Path $PSScriptRoot '../tools/health_metrics.py') (Join-Path $root 'tools')
    @'
param($ProjectName,$ComposeFile,$EnvFile,$AdditionalService,[switch]$AllowPendingDraft)
$stamp=[DateTime]::UtcNow.ToString('o')
$project=$ProjectName
$code=0
$status='healthy'
$services=@(
    @{service='admin';state='running';health='healthy';ready=$true},
    @{service='asterisk';state='running';health='healthy';ready=$true}
)
$deployment=@{status='startup-matched';draft_revision=3;generated_revision=3;engine_revision=3}
$counts=@{active_calls=0;active_channels=0}
$issues=@()
switch ($EnvFile) {
    'degraded' { $code=1;$status='degraded';$issues=@('synthetic private issue') }
    'unavailable' { $code=2;$status='unavailable';$services=@();$deployment=$null;$counts=$null;$issues=@('synthetic private issue') }
    'wrong-project' { $project='wrong-project' }
    'wrong-status' { $code=1 }
    'extra-output' { Write-Output 'synthetic extra output' }
    'bad-json' { Write-Output 'invalid'; exit 0 }
}
@{timestamp_utc=$stamp;project=$project;status=$status;services=$services;deployment=$deployment;counts=$counts;issues=$issues} | ConvertTo-Json -Depth 5 -Compress
exit $code
'@ | Set-Content -Encoding Ascii (Join-Path $root 'health.ps1')
    $publisher=Join-Path $root 'publish-health.ps1'
    $file=Join-Path $root 'pbx.prom'
    $python=(Get-Command python -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
    & $python --version
    # Verify interpreter and the same synthetic payload before testing the wrapper.
    $direct=Join-Path $root 'direct.prom'
    $synthetic=& (Join-Path $root 'health.ps1') -ProjectName 'pbx-ci' -EnvFile 'healthy'
    $synthetic | & $python (Join-Path $root 'tools/health_metrics.py') $direct --expected-project pbx-ci --expected-status healthy
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $direct)) {
        $synthetic | & $python -c 'import sys; sys.path.insert(0, sys.argv[1]); from health_metrics import parse; parse(sys.stdin.buffer.read())' (Join-Path $root 'tools')
        throw 'Direct synthetic adapter test failed.'
    }
    foreach ($entry in @(@('healthy',0),@('degraded',1),@('unavailable',2))) {
        $raw=& $publisher -OutputFile $file -ProjectName 'pbx-ci' -EnvFile $entry[0] -PythonExe $python
        $code=$LASTEXITCODE
        $result=$raw | ConvertFrom-Json
        if ($code -ne $entry[1] -or $result.exit_code -ne $code -or -not $result.published -or $result.probe_exit -ne $code) { throw "Unexpected publication result for $($entry[0]): $raw (native exit $code)" }
        $expected='pbx_probe_status{project="pbx-ci",status="'+$entry[0]+'"} 1'
        $metrics=Get-Content $file -Raw
        if (-not $metrics.Contains($expected) -or $metrics.Contains('synthetic private issue')) { throw 'Wrong or unfiltered published metrics.' }
    }
    $prior=Get-Content $file -Raw
    foreach ($mode in @('wrong-project','wrong-status','extra-output','bad-json')) {
        $raw=& $publisher -OutputFile $file -ProjectName 'pbx-ci' -EnvFile $mode -PythonExe $python
        $code=$LASTEXITCODE
        if ($code -ne 3 -or ($raw | ConvertFrom-Json).published -or (Get-Content $file -Raw) -cne $prior) { throw "Invalid snapshot replaced prior file: $mode" }
    }
    $raw=& $publisher -OutputFile (Join-Path $root 'missing/pbx.prom') -ProjectName 'pbx-ci' -PythonExe $python
    if ($LASTEXITCODE -ne 3 -or ($raw | ConvertFrom-Json).published) { throw 'Missing output directory was not rejected.' }
    Write-Host 'Windows one-shot health publication: healthy/degraded/unavailable, exact identity and prior snapshot retention passed.'
} finally {
    Remove-Item -Path $root -Recurse -Force -ErrorAction SilentlyContinue
}
# Expected negative subprocess exits are already asserted above. Return success
# only after every assertion and cleanup completed, rather than leaking the
# last intentional negative exit into the surrounding GitHub Actions shell.
exit 0
