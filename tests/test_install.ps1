$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot '..\install.ps1') -FunctionsOnly
function Expect-Refused([scriptblock]$Block) {
    $refused=$false
    try { & $Block } catch { $refused=$true }
    if (-not $refused) { throw 'Unsafe install input was not refused.' }
}
Assert-PbxFreshProject 'pbx' @() @() @()
Expect-Refused { Assert-PbxFreshProject 'pbx' @('fixture') @() @() }
Expect-Refused { Assert-PbxFreshProject 'pbx' @() @('pbx_state') @() }
Expect-Refused { Assert-PbxFreshProject 'pbx' @() @() @('pbx_default') }
Expect-Refused { Assert-PbxFreshProject 'PBX' @() @() @() }
$config=[pscustomobject]@{
    name='pbx'
    services=[pscustomobject]@{admin=[pscustomobject]@{build='backend'};asterisk=[pscustomobject]@{build='asterisk'}}
    volumes=[pscustomobject]@{}
    networks=[pscustomobject]@{default=[pscustomobject]@{name='pbx_default';external=$false}}
}
foreach ($name in @('state','generated','asterisk-data','asterisk-spool','cdr','telemetry','voice-preview')) {
    $config.volumes | Add-Member -MemberType NoteProperty -Name $name -Value ([pscustomobject]@{name="pbx_$name";external=$false})
}
Assert-PbxInstallConfig $config 'pbx'
$config.volumes.state.name='unrelated_state'
Expect-Refused { Assert-PbxInstallConfig $config 'pbx' }
$config.volumes.state.name='pbx_state'
$config.volumes.state.external=$true
Expect-Refused { Assert-PbxInstallConfig $config 'pbx' }
$config.volumes.state.external=$false
$config.networks.default.external=$true
Expect-Refused { Assert-PbxInstallConfig $config 'pbx' }
$config.networks.default.external=$false
$config.services | Add-Member -MemberType NoteProperty -Name extra -Value ([pscustomobject]@{build='extra'})
Expect-Refused { Assert-PbxInstallConfig $config 'pbx' }
Write-Host 'Fresh-install collision and exact base layout refusal checks passed.'
