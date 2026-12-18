[CmdletBinding()]
param([switch]$FunctionsOnly)
$ErrorActionPreference = 'Stop'

function Expand-PbxPortRange([string]$Range) {
    if ($Range -notmatch '^(\d{1,5})(?:-(\d{1,5}))?$') { throw 'Unsupported published port format.' }
    $first = [int]$Matches[1]
    $last = if ($Matches[2]) { [int]$Matches[2] } else { $first }
    if ($first -lt 1 -or $last -gt 65535 -or $last -lt $first -or ($last - $first) -gt 1000) { throw 'Unsupported port range.' }
    return $first..$last
}
function Test-PbxAddressOverlap([string]$Expected, [string]$Occupied) {
    # IPv6 wildcard sockets may also occupy IPv4, depending on socket settings.
    return ($Expected -eq '0.0.0.0' -or $Occupied -in @('0.0.0.0', '::') -or $Expected -eq $Occupied)
}
function Read-PbxPortExclusions([string]$Protocol, [string[]]$Lines) {
    # Parse the numeric columns, not localized headings; ignore optional *.
    foreach ($line in $Lines) {
        if ($line -match '^\s*(\d{1,5})\s+(\d{1,5})\s*\*?\s*$') {
            [pscustomobject]@{ Protocol = $Protocol; First = [int]$Matches[1]; Last = [int]$Matches[2] }
        }
    }
}
function Get-PbxPublishedPorts($Config) {
    foreach ($service in $Config.services.PSObject.Properties) {
        foreach ($mapping in @($service.Value.ports)) {
            if ($null -eq $mapping) { continue }
            if (-not $mapping.published) { throw 'Random host ports are not supported by this preflight.' }
            $hostIp = if ($mapping.host_ip) { [string]$mapping.host_ip } else { '0.0.0.0' }
            $parsed = $null
            if (-not [System.Net.IPAddress]::TryParse($hostIp, [ref]$parsed) -or $parsed.AddressFamily -ne [System.Net.Sockets.AddressFamily]::InterNetwork) {
                throw 'This preflight supports explicit IPv4 host bindings only.'
            }
            $protocol = [string]$mapping.protocol
            if (-not $protocol) { $protocol = 'tcp' }
            if ($protocol -notin @('tcp','udp')) { throw 'Unsupported host port protocol.' }
            $ports = @(Expand-PbxPortRange ([string]$mapping.published))
            $targets = @(Expand-PbxPortRange ([string]$mapping.target))
            if ($ports.Count -ne $targets.Count) { throw 'Host and container port ranges differ.' }
            for ($i = 0; $i -lt $ports.Count; $i++) {
                [pscustomobject]@{ Service = $service.Name; Address = $hostIp; Protocol = $protocol; Port = $ports[$i]; Target = $targets[$i] }
            }
        }
    }
}
function Find-PbxPortConflicts($Expected, $Existing, $Occupied, $Excluded) {
    foreach ($mapping in $Expected) {
        $alreadyPublished = @($Existing | Where-Object {
            $_.Service -eq $mapping.Service -and $_.Protocol -eq $mapping.Protocol -and
            $_.Port -eq $mapping.Port -and $_.Address -eq $mapping.Address -and $_.Target -eq $mapping.Target
        }).Count -gt 0
        if ($alreadyPublished) { continue }
        foreach ($endpoint in @($Occupied | Where-Object {
            $_.Protocol -eq $mapping.Protocol -and $_.LocalPort -eq $mapping.Port -and
            (Test-PbxAddressOverlap $mapping.Address $_.LocalAddress)
        })) {
            [pscustomobject]@{ Mapping = $mapping; Reason = 'Listener'; PID = $endpoint.OwningProcess }
        }
        foreach ($range in @($Excluded | Where-Object {
            $_.Protocol -eq $mapping.Protocol -and $_.First -le $mapping.Port -and $_.Last -ge $mapping.Port
        })) {
            [pscustomobject]@{ Mapping = $mapping; Reason = 'Windows reserved range'; PID = $null }
        }
    }
}
if ($FunctionsOnly) { return }

if ($env:OS -ne 'Windows_NT') { throw 'Run this preflight on the Windows Docker host.' }
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { throw 'Docker Desktop is required.' }
Push-Location $PSScriptRoot
try {
    $engine = docker info --format '{{.OSType}}'
    if ($LASTEXITCODE -ne 0 -or "$engine".Trim() -ne 'linux') { throw 'Start Docker Desktop in Linux container mode.' }
    $dockerHost = $env:DOCKER_HOST
    if (-not $dockerHost) {
        $dockerHost = docker context inspect --format '{{.Endpoints.docker.Host}}'
        if ($LASTEXITCODE -ne 0) { throw 'Could not determine Docker context.' }
    }
    if ("$dockerHost" -notmatch '^npipe:') { throw 'Use a local Windows Docker Desktop named-pipe context; remote engine ports cannot be checked here.' }
    $json = docker compose config --format json
    if ($LASTEXITCODE -ne 0) { throw 'Compose configuration invalid. Initialize .env privately or use install.ps1.' }
    # Resolved configuration may contain secrets; never print it.
    $config = ($json -join "`n") | ConvertFrom-Json
    $expected = @(Get-PbxPublishedPorts $config)
    $existing = @()
    foreach ($service in @($expected.Service | Sort-Object -Unique)) {
        $ids = @(docker compose ps --status running -q $service)
        if ($LASTEXITCODE -ne 0) { throw 'Could not inspect running PBX services.' }
        foreach ($id in $ids) {
            if (-not $id) { continue }
            $raw = docker inspect --format '{{json .NetworkSettings.Ports}}' $id
            if ($LASTEXITCODE -ne 0) { throw 'Could not inspect running container port bindings.' }
            $bindings = ($raw -join "`n") | ConvertFrom-Json
            foreach ($port in $bindings.PSObject.Properties) {
                $target, $protocol = $port.Name.Split('/')
                foreach ($binding in @($port.Value)) {
                    if ($null -eq $binding) { continue }
                    $existing += [pscustomobject]@{Service=$service; Address=$binding.HostIp; Port=[int]$binding.HostPort; Target=[int]$target; Protocol=$protocol}
                }
            }
        }
    }
    $localAddresses = @(Get-NetIPAddress -AddressFamily IPv4 | Select-Object -ExpandProperty IPAddress)
    foreach ($address in @($expected.Address | Sort-Object -Unique)) {
        if ($address -eq '0.0.0.0') { Write-Warning 'Wildcard binding publishes ports on all host interfaces; prefer loopback or a dedicated private address.' }
        elseif ($address -ne '127.0.0.1' -and $address -notin $localAddresses) { throw "Configured binding address $address is not assigned to this Windows host." }
    }
    $occupied = @()
    $occupied += Get-NetUDPEndpoint | Select-Object LocalAddress, LocalPort, OwningProcess, @{Name='Protocol';Expression={'udp'}}
    $occupied += Get-NetTCPConnection -State Listen | Select-Object LocalAddress, LocalPort, OwningProcess, @{Name='Protocol';Expression={'tcp'}}
    $excluded = @()
    foreach ($protocol in @('udp','tcp')) {
        $lines = netsh interface ipv4 show excludedportrange "protocol=$protocol"
        if ($LASTEXITCODE -ne 0) { throw "Could not inspect Windows $protocol port reservations." }
        $excluded += @(Read-PbxPortExclusions $protocol $lines)
    }
    $conflicts = @(Find-PbxPortConflicts $expected $existing $occupied $excluded)
    foreach ($item in $conflicts) {
        $mapping = $item.Mapping
        $description = $item.Reason
        if ($item.PID) {
            $process = Get-Process -Id $item.PID -ErrorAction SilentlyContinue
            $description += " PID $($item.PID) ($($process.ProcessName))"
        }
        Write-Warning "$($mapping.Service) $($mapping.Protocol.ToUpperInvariant()) $($mapping.Address):$($mapping.Port) - $description"
    }
    if ($conflicts.Count) {
        throw 'Host port conflict detected. Review the warnings and choose non-conflicting ports or a separate host; no existing process/service has been stopped.'
    }
    Write-Host "Preflight passed: checked $($expected.Count) published port mappings (existing matching PBX bindings excluded). No host changes made."
    Write-Host 'This is a point-in-time check, not proof of media, firewall, Docker networking, or carrier connectivity.'
} finally { Pop-Location }
