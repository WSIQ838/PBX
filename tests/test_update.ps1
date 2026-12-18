$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot '..\update.ps1') -ExpectedCommit ('a'*40) -FunctionsOnly
function Expect-Refused([scriptblock]$Block) {
    $refused=$false
    try { & $Block } catch { $refused=$true }
    if (-not $refused) { throw 'Unsafe input was not refused.' }
}
Assert-PbxCleanRevision ('a'*40) ('a'*40) @()
Expect-Refused { Assert-PbxCleanRevision ('b'*40) ('a'*40) @() }
Expect-Refused { Assert-PbxCleanRevision ('a'*40) ('a'*40) @(' M backend/main.py') }
Assert-PbxIdle @('0 active channels','0 active calls','2 calls processed')
Expect-Refused { Assert-PbxIdle @('0 active channels','1 active calls') }
Expect-Refused { Assert-PbxIdle @('No command') }
Assert-PbxBaseProject @('admin','asterisk') @('C:\PBX\compose.yaml','C:\PBX\compose.yaml')
Expect-Refused { Assert-PbxBaseProject @('admin','asterisk','messaging') @('compose.yaml','compose.yaml') }
Expect-Refused { Assert-PbxBaseProject @('admin','asterisk') @('compose.yaml,compose.secure.yaml','compose.yaml') }
Write-Host 'Update safety policy checks passed.'
