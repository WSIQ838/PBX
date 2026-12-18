$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot '../health.ps1') -FunctionsOnly
function Assert-Equal($Actual,$Expected) {
    if ($Actual -ne $Expected) { throw "Expected $Expected, got $Actual" }
}
$array='[{"Service":"admin","State":"running","Health":"healthy"},{"Service":"asterisk","State":"running","Health":"healthy"}]'
$rows=@(Read-PbxComposeRows @($array))
Assert-Equal $rows.Count 2
$checks=@(Get-PbxServiceChecks $rows @('admin','asterisk','receiver'))
Assert-Equal $checks[0].ready $true
Assert-Equal $checks[1].ready $true
Assert-Equal $checks[2].state 'missing'
$rows=@(Read-PbxComposeRows @('{"Service":"admin","State":"running","Health":"starting"}','{"Service":"asterisk","State":"running","Health":""}','{"Service":"receiver","State":"running","Health":""}'))
$checks=@(Get-PbxServiceChecks $rows @('admin','asterisk','receiver'))
Assert-Equal $checks[0].ready $false
Assert-Equal $checks[1].ready $false
Assert-Equal $checks[2].ready $true
$counts=Read-PbxChannelCounts @('2 active channels','1 active calls','7 calls processed')
Assert-Equal $counts.active_channels 2
Assert-Equal $counts.active_calls 1
$failed=$false
try { Read-PbxChannelCounts @('No objects found') } catch { $failed=$true }
Assert-Equal $failed $true
$raw='{"status":"draft-pending","draft_revision":3,"generated_revision":2,"engine_revision":2,"snapshot":"not-exposed","secret":"not-exposed"}' | ConvertFrom-Json
$deployment=Read-PbxDeployment $raw
Assert-Equal $deployment.status 'draft-pending'
Assert-Equal $deployment.engine_revision 2
Assert-Equal (@($deployment.PSObject.Properties.Name).Count) 4
Write-Host 'Read-only Windows monitoring policy checks passed.'
