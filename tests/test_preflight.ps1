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
$remote = '{"services":{"admin":{"environment":{"PBX_REMOTE_PHONE_IP":"10.42.0.1","PBX_EXTERNAL_HOST":"10.42.0.1","PBX_SIP_PORT":"5061","PBX_SIP_SECURITY":"tls-srtp"},"ports":[{"host_ip":"127.0.0.1","protocol":"tcp","published":"8445","target":8080}]},"asterisk":{"environment":{"PBX_REMOTE_PHONE_IP":"10.42.0.1","PBX_SIP_SECURITY":"tls-srtp"},"ports":[{"host_ip":"10.42.0.1","protocol":"tcp","published":"5061","target":5061},{"host_ip":"10.42.0.1","protocol":"udp","published":"10000-10200","target":"10000-10200"}]}}}' | ConvertFrom-Json
Assert-Equal (Test-PbxRemotePhoneConfig $remote) '10.42.0.1'
function Assert-Refused($fixture) {
    $refused = $false
    try { $null = Test-PbxRemotePhoneConfig $fixture } catch { $refused = $true }
    Assert-Equal $refused $true
}
$remote.services.admin.ports[0].host_ip = '0.0.0.0'
Assert-Refused $remote
$remote.services.admin.ports[0].host_ip = '127.0.0.1'
$remote.services.asterisk.ports[0].protocol = 'udp'
Assert-Refused $remote
$remote.services.asterisk.ports[0].protocol = 'tcp'
$remote.services.admin.environment.PBX_REMOTE_PHONE_IP = '203.0.113.17'
Assert-Refused $remote
Write-Host 'Windows preflight policy checks passed.' 
