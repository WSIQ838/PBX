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

# Existing mount identity, exact access modes, and deterministic lease.
function New-FixtureMount([string]$Name,[string]$Destination,[bool]$RW) {
    [pscustomobject]@{Type='volume';Driver='local';Name="pbx_$Name";Destination=$Destination;RW=$RW}
}
$admin=@(
    (New-FixtureMount 'state' '/state' $true)
    (New-FixtureMount 'generated' '/generated' $true)
    (New-FixtureMount 'cdr' '/cdr' $false)
    (New-FixtureMount 'telemetry' '/telemetry' $false)
    (New-FixtureMount 'voice-preview' '/voice' $false)
)
Assert-PbxUpgradeMounts 'admin' 'pbx' $admin
$roundTrip=ConvertFrom-Json -InputObject (ConvertTo-Json -InputObject $admin -Compress)
Assert-PbxUpgradeMounts 'admin' 'pbx' @($roundTrip)
Expect-Refused { Assert-PbxUpgradeMounts 'admin' 'pbx' $admin[0..3] }
Expect-Refused { Assert-PbxUpgradeMounts 'admin' 'another' $admin }
$admin[2].RW=$true
Expect-Refused { Assert-PbxUpgradeMounts 'admin' 'pbx' $admin }
$admin[2].RW=$false
$admin[4].Type='bind'
Expect-Refused { Assert-PbxUpgradeMounts 'admin' 'pbx' $admin }
$admin[4].Type='volume'
$admin[4].Destination='/state'
Expect-Refused { Assert-PbxUpgradeMounts 'admin' 'pbx' $admin }

# Use concatenation to construct exact synthetic container/image identities.
$adminRow=('admin|'+('b'*64)+'|sha256:'+('c'*64)+'|2026-01-01T00:00:00.123Z')
$asteriskRow=('asterisk|'+('d'*64)+'|sha256:'+('e'*64)+'|2026-01-01T00:00:00.123Z')
$original=Get-PbxPlanDigest ('a'*40) 'pbx' ('1'*64) ('2'*64) ('3'*64) @($adminRow,$asteriskRow)
$reordered=Get-PbxPlanDigest ('a'*40) 'pbx' ('1'*64) ('2'*64) ('3'*64) @($asteriskRow,$adminRow)
if ($original -cne $reordered -or $original -cnotmatch '^[a-f0-9]{64}$') { throw 'Plan is not canonical.' }
foreach ($alternative in @(
    (Get-PbxPlanDigest ('a'*40) 'pbx' ('0'*64) ('2'*64) ('3'*64) @($adminRow,$asteriskRow))
    (Get-PbxPlanDigest ('a'*40) 'pbx' ('1'*64) ('0'*64) ('3'*64) @($adminRow,$asteriskRow))
    (Get-PbxPlanDigest ('a'*40) 'pbx' ('1'*64) ('2'*64) ('0'*64) @($adminRow,$asteriskRow))
    (Get-PbxPlanDigest ('a'*40) 'pbx' ('1'*64) ('2'*64) ('3'*64) @($adminRow.Replace('2026-01-01','2026-01-02'),$asteriskRow))
)) { if ($alternative -ceq $original) { throw 'A material plan change retained the same digest.' } }
Expect-Refused { Get-PbxPlanDigest ('a'*40) 'pbx' ('1'*64) ('2'*64) ('3'*64) @($adminRow,$adminRow) }

# Check bytes, not only the operator attestation. This is a synthetic header,
# NOT a valid authenticated backup; the function must not claim authenticity.
$folder=Join-Path ([IO.Path]::GetTempPath()) ('pbx-upgrade-test-'+[Guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($folder)
try {
    $file=Join-Path $folder 'synthetic.pbxvolume'
    $bytes=New-Object byte[] 120
    [Array]::Copy([Text.Encoding]::ASCII.GetBytes('PBXVOLUMES'),$bytes,10)
    $bytes[10]=1
    [IO.File]::WriteAllBytes($file,$bytes)
    $hash=(Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash
    if ((Read-PbxUpgradeArchive $file $hash) -ne $hash) { throw 'Exact archive hash refused.' }
    Expect-Refused { Read-PbxUpgradeArchive $file ('0'*64) }
    $bytes[10]=2
    [IO.File]::WriteAllBytes($file,$bytes)
    Expect-Refused { Read-PbxUpgradeArchive $file ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash) }
} finally { [IO.Directory]::Delete($folder,$true) }
Write-Host 'Upgrade mount, archive and plan binding policy checks passed.'
