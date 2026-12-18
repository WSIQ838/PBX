# Explicit operator-run signing of a previously reviewed unsigned installer.
# Does not import certificates, handle private keys, install the app, or publish files.
[CmdletBinding(SupportsShouldProcess, ConfirmImpact='High')]
param(
    [Parameter(Mandatory)][string]$UnsignedInstaller,
    [Parameter(Mandatory)][ValidatePattern('^[A-Fa-f0-9]{64}$')][string]$ExpectedUnsignedSha256,
    [Parameter(Mandatory)][ValidatePattern('^[A-Fa-f0-9]{40}$')][string]$CertificateThumbprint,
    [Parameter(Mandatory)][string]$SignToolPath,
    [Parameter(Mandatory)][uri]$TimestampServer,
    [Parameter(Mandatory)][string]$SignedInstaller
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT') { throw 'Run on a trusted Windows signing workstation.' }
if (-not $TimestampServer.IsAbsoluteUri -or $TimestampServer.Scheme -ne 'https' -or
    -not $TimestampServer.Host -or $TimestampServer.UserInfo -or $TimestampServer.Query -or $TimestampServer.Fragment) {
    throw 'Provide an explicit trusted HTTPS RFC 3161 timestamp URL without credentials, query or fragment.'
}
$source = Get-Item -LiteralPath $UnsignedInstaller
$tool = Get-Item -LiteralPath $SignToolPath
if ($source.PSIsContainer -or ($source.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
    $source.Name -notmatch '^PBX-Desktop-[0-9]+\.[0-9]+\.[0-9]+-x64-Setup\.exe$' -or
    $source.Length -lt 1MB -or $source.Length -gt 512MB) {
    throw 'Expected a reviewed unsigned PBX Windows x64 installer.'
}
if ($tool.PSIsContainer -or $tool.Name -ne 'signtool.exe' -or ($tool.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
    throw 'Supply the Windows SDK signtool.exe path explicitly.'
}
$dest = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($SignedInstaller)
$parent = Get-Item -LiteralPath ([IO.Path]::GetDirectoryName($dest))
if (-not $parent.PSIsContainer -or ($parent.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
    [IO.Path]::GetExtension($dest) -ne '.exe' -or (Test-Path -LiteralPath $dest)) {
    throw 'A new .exe output in an existing protected directory is required; no overwrite.'
}
if ((Get-FileHash -LiteralPath $source.FullName -Algorithm SHA256).Hash -ne $ExpectedUnsignedSha256) {
    throw 'Unsigned installer SHA-256 does not match reviewed build artifact.'
}
if ((Get-AuthenticodeSignature -LiteralPath $source.FullName).Status -ne 'NotSigned') {
    throw 'Expected unsigned installer; existing or invalid signatures are not replaced.'
}
$toolSignature = Get-AuthenticodeSignature -LiteralPath $tool.FullName
if ($toolSignature.Status -ne 'Valid' -or -not $toolSignature.SignerCertificate -or
    $toolSignature.SignerCertificate.Subject -notmatch '(?:^|,\s*)O=Microsoft Corporation(?:,|$)') {
    throw 'Windows SDK signing tool must have a valid Microsoft publisher signature.'
}
$cert = Get-Item -LiteralPath ("Cert:\CurrentUser\My\" + $CertificateThumbprint)
$now = Get-Date
$eku = @($cert.EnhancedKeyUsageList | ForEach-Object { $_.ObjectId })
if (-not $cert.HasPrivateKey -or $now -lt $cert.NotBefore -or $now -gt $cert.NotAfter -or
    $eku -notcontains '1.3.6.1.5.5.7.3.3') {
    throw 'The selected CurrentUser code-signing certificate must be valid and have an accessible private key.'
}
if (-not $PSCmdlet.ShouldProcess($dest, 'Create and timestamp a signed installer copy using the selected certificate')) { return }
# The original unsigned artifact is preserved. Copy to an exclusive temporary
# file in the protected destination directory before invoking the signing tool.
$temp = Join-Path $parent.FullName ('.pbx-signing-' + [Guid]::NewGuid().ToString('N') + '.exe')
$owned = $false
try {
    $out = [IO.File]::Open($temp,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
    $owned = $true
    try {
        $in = [IO.File]::Open($source.FullName,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
        try { $in.CopyTo($out) } finally { $in.Dispose() }
    } finally { $out.Dispose() }
    if ((Get-FileHash -LiteralPath $temp -Algorithm SHA256).Hash -ne $ExpectedUnsignedSha256) {
        throw 'Staged input SHA-256 changed; signing refused.'
    }
    & $tool.FullName sign /s My /sha1 $CertificateThumbprint /fd SHA256 /tr $TimestampServer.AbsoluteUri /td SHA256 $temp
    if ($LASTEXITCODE -ne 0) { throw 'SignTool signing or timestamping failed.' }
    & $tool.FullName verify /pa /all /tw $temp
    if ($LASTEXITCODE -ne 0) { throw 'SignTool verification failed or returned a warning.' }
    $signed = Get-AuthenticodeSignature -LiteralPath $temp
    if ($signed.Status -ne 'Valid' -or -not $signed.SignerCertificate -or
        $signed.SignerCertificate.Thumbprint -ne $CertificateThumbprint -or -not $signed.TimeStamperCertificate) {
        throw 'Expected a valid timestamped signature by the exact selected publisher.'
    }
    $signedHash = (Get-FileHash -LiteralPath $temp -Algorithm SHA256).Hash
    # Two-argument Move refuses an existing destination. Same-directory rename
    # publishes only the completely signed and checked artifact.
    [IO.File]::Move($temp,$dest)
    $owned = $false
    [pscustomobject]@{
        Installer = $dest
        UnsignedSHA256 = $ExpectedUnsignedSha256.ToUpperInvariant()
        SignedSHA256 = $signedHash
        CertificateThumbprint = $signed.SignerCertificate.Thumbprint
        TimestampCertificateThumbprint = $signed.TimeStamperCertificate.Thumbprint
    }
} finally {
    if ($owned -and (Test-Path -LiteralPath $temp)) { Remove-Item -LiteralPath $temp -Force }
}
