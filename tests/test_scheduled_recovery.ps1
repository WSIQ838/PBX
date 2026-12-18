$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot '..\scheduled-recovery.ps1') -ExpectedCommit ('a'*40) -Directory 'C:\Archive' -PassphraseFile 'C:\Secrets\passphrase' -FunctionsOnly
function Expect-Refused([scriptblock]$Block) {
    $refused=$false
    try { & $Block } catch { $refused=$true }
    if (-not $refused) { throw 'Unsafe scheduled recovery input was not refused.' }
}
Assert-RecoveryVolume 'pbx' 'state' 'pbx|state' @()
Expect-Refused { Assert-RecoveryVolume 'pbx' 'state' 'other|state' @() }
Expect-Refused { Assert-RecoveryVolume 'pbx' 'state' 'pbx|generated' @() }
Expect-Refused { Assert-RecoveryVolume 'pbx' 'state' 'pbx|state' @('running-container') }
Assert-RecoveryPaths 'C:\PBX' 'C:\PBX-Archives' 'C:\Secrets\passphrase'
Expect-Refused { Assert-RecoveryPaths 'C:\PBX' 'C:\PBX\Archives' 'C:\Secrets\passphrase' }
Expect-Refused { Assert-RecoveryPaths 'C:\PBX' 'C:\' 'C:\Secrets\passphrase' }
Expect-Refused { Assert-RecoveryPaths 'C:\PBX' 'C:\PBX-Archives' 'C:\PBX-Archives\passphrase' }
Expect-Refused { Assert-RecoveryPaths 'C:\PBX' 'C:\PBX-Archives' 'C:\PBX\passphrase' }
Write-Host 'Scheduled recovery offline and path safety policy checks passed.'
