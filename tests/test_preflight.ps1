$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '../preflight.ps1') -FunctionsOnly
function Assert-Equal($Actual, $Expected) {
    if ($Actual -ne $Expected) { throw "Expected $Expected, got $Actual" }
}
Assert-Equal (@(Expand-PbxPortRange '10000-10200').Count) 201
Assert-Equal (@(Expand-PbxPortRange '5060').Count) 1
Assert-Equal (Test-PbxAddressOverlap '127.0.0.1' '0.0.0.0') $true
Assert-Equal (Test-PbxAddressOverlap '127.0.0.1' '192.168.1.202') $false
Assert-Equal (Test-PbxAddressOverlap '192.168.1.202' '::') $true
$ranges = @(Read-PbxPortExclusions 'udp' @('Start Port End Port','   50000     50059 *','  5060   5062'))
Assert-Equal $ranges.Count 2
Assert-Equal $ranges[1].First 5060
$config = '{"services":{"asterisk":{"ports":[{"host_ip":"127.0.0.1","protocol":"udp","published":"5060","target":5060},{"host_ip":"127.0.0.1","protocol":"udp","published":"10000-10200","target":"10000-10200"}]}}}' | ConvertFrom-Json
$expected = @(Get-PbxPublishedPorts $config)
Assert-Equal $expected.Count 202
$occupied = @([pscustomobject]@{Protocol='udp';LocalPort=5060;LocalAddress='0.0.0.0';OwningProcess=4556})
$conflicts = @(Find-PbxPortConflicts $expected @() $occupied $ranges)
Assert-Equal $conflicts.Count 2
Assert-Equal $conflicts[0].PID 4556
$conflicts = @(Find-PbxPortConflicts $expected @($expected[0]) $occupied $ranges)
Assert-Equal $conflicts.Count 0
Write-Host 'Windows preflight policy checks passed.'
