[CmdletBinding()]
param([switch]$FunctionsOnly, [switch]$RemotePhones, [string]$VpnInterfaceAlias, [string]$EnvFile, [string]$ProjectName, [switch]$MixedDesk, [switch]$MixedCarrier, [string]$MediaInterfaceAlias)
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
function Test-PbxRemotePhoneConfig($Config) {
    $address = [string]$Config.services.admin.environment.PBX_REMOTE_PHONE_IP
    # Only canonical RFC1918 IPv4 addresses; actual interface assignment is
    # independently checked on the host, not inferred from private addressing.
    $parsed = $null
    if (-not [System.Net.IPAddress]::TryParse($address,[ref]$parsed) -or $parsed.AddressFamily -ne [System.Net.Sockets.AddressFamily]::InterNetwork -or $parsed.ToString() -ne $address) {
        throw 'Remote phone bind must be a canonical private IPv4 address.'
    }
    $b = $parsed.GetAddressBytes()
    if (-not ($b[0] -eq 10 -or ($b[0] -eq 172 -and $b[1] -ge 16 -and $b[1] -le 31) -or ($b[0] -eq 192 -and $b[1] -eq 168))) {
        throw 'Remote phone bind must be an RFC1918 address.'
    }
    $admin = $Config.services.admin.environment
    $engine = $Config.services.asterisk.environment
    if ($admin.PBX_SIP_SECURITY -ne 'tls-srtp' -or $engine.PBX_SIP_SECURITY -ne 'tls-srtp' -or
        $admin.PBX_EXTERNAL_HOST -ne $address -or $engine.PBX_REMOTE_PHONE_IP -ne $address -or
        [string]$admin.PBX_SIP_PORT -ne '5061' -or $admin.PBX_SECURE_CARRIERS -eq '1' -or $engine.PBX_SECURE_CARRIERS -eq '1') {
        throw 'Remote phone lab requires matching TLS-only, internal-only configuration.'
    }
    $ports = @(Get-PbxPublishedPorts $Config)
    $web = @($ports | Where-Object {$_.Service -eq 'admin'})
    $sip = @($ports | Where-Object {$_.Service -eq 'asterisk' -and $_.Protocol -eq 'tcp'})
    $rtp = @($ports | Where-Object {$_.Service -eq 'asterisk' -and $_.Protocol -eq 'udp'})
    if ($ports.Count -ne 203 -or $web.Count -ne 1 -or $web[0].Address -ne '127.0.0.1' -or $web[0].Protocol -ne 'tcp' -or $web[0].Target -ne 8080 -or
        $sip.Count -ne 1 -or $sip[0].Address -ne $address -or $sip[0].Port -ne 5061 -or $sip[0].Target -ne 5061 -or
        $rtp.Count -ne 201 -or @($rtp | Where-Object {$_.Address -ne $address -or $_.Port -ne $_.Target -or $_.Port -lt 10000 -or $_.Port -gt 10200}).Count -ne 0 -or
        @($rtp.Port | Sort-Object -Unique).Count -ne 201) {
        throw 'Unexpected remote phone port mappings; keep HTTPS loopback and SIP/RTP on the explicit VPN address only.'
    }
    return $address
}
function Test-PbxMixedDeskConfig($Config, [bool]$WithCarrier) {
    $admin = $Config.services.admin.environment
    $engine = $Config.services.asterisk.environment
    $address = [string]$admin.PBX_ICE_MEDIA_IP
    $parsed = $null
    if (-not [System.Net.IPAddress]::TryParse($address,[ref]$parsed) -or $parsed.AddressFamily -ne [System.Net.Sockets.AddressFamily]::InterNetwork -or $parsed.ToString() -ne $address) {
        throw 'Mixed desk media bind must be a canonical private IPv4 address.'
    }
    $b = $parsed.GetAddressBytes()
    if (-not ($b[0] -eq 10 -or ($b[0] -eq 172 -and $b[1] -ge 16 -and $b[1] -le 31) -or ($b[0] -eq 192 -and $b[1] -eq 168))) {
        throw 'Mixed desk media bind must be a private RFC1918 address.'
    }
    $wss = @(Expand-PbxPortRange ([string]$admin.PBX_SIP_PORT))
    if ($wss.Count -ne 1 -or $wss[0] -eq 5063 -or ($WithCarrier -and $wss[0] -eq 5061) -or
        $admin.PBX_SIP_SECURITY -ne 'wss-dtls' -or $engine.PBX_SIP_SECURITY -ne 'wss-dtls' -or
        $admin.PBX_WEBRTC_DESK_TLS -ne '1' -or $engine.PBX_WEBRTC_DESK_TLS -ne '1' -or
        [string]::IsNullOrWhiteSpace($admin.PBX_EXTERNAL_HOST) -or
        $admin.PBX_REMOTE_PHONE_IP -or $engine.PBX_REMOTE_PHONE_IP) {
        throw 'Mixed desk lab requires matching WebRTC and private TLS desk policy.'
    }
    if ($WithCarrier) {
        if ($admin.PBX_SECURE_CARRIERS -ne '1' -or $engine.PBX_SECURE_CARRIERS -ne '1' -or
            [string]::IsNullOrWhiteSpace($admin.PBX_CARRIER_EXTERNAL_HOST) -or
            $admin.PBX_CARRIER_EXTERNAL_HOST -cne $engine.PBX_CARRIER_EXTERNAL_HOST) {
            throw 'Mixed lab carrier policy is missing or differs between services.'
        }
    } elseif ($admin.PBX_SECURE_CARRIERS -eq '1' -or $engine.PBX_SECURE_CARRIERS -eq '1') {
        throw 'Carrier overlay must be explicitly selected.'
    }
    $ports = @(Get-PbxPublishedPorts $Config)
    $web = @($ports | Where-Object {$_.Service -eq 'admin'})
    $tcp = @($ports | Where-Object {$_.Service -eq 'asterisk' -and $_.Protocol -eq 'tcp'})
    $rtp = @($ports | Where-Object {$_.Service -eq 'asterisk' -and $_.Protocol -eq 'udp'})
    $browser = @($tcp | Where-Object {$_.Address -eq $address -and $_.Port -eq $wss[0] -and $_.Target -eq 8089})
    $desk = @($tcp | Where-Object {$_.Address -eq $address -and $_.Port -eq 5063 -and $_.Target -eq 5063})
    $carrier = @($tcp | Where-Object {$_.Address -eq '127.0.0.1' -and $_.Port -eq 5061 -and $_.Target -eq 5061})
    $carrierCount = [int]$WithCarrier
    if ($ports.Count -ne (204+$carrierCount) -or $web.Count -ne 1 -or
        $web[0].Address -ne '127.0.0.1' -or $web[0].Protocol -ne 'tcp' -or $web[0].Target -ne 8080 -or
        $tcp.Count -ne (2+$carrierCount) -or $browser.Count -ne 1 -or $desk.Count -ne 1 -or $carrier.Count -ne $carrierCount -or
        $rtp.Count -ne 201 -or @($rtp | Where-Object {$_.Address -ne $address -or $_.Port -ne $_.Target -or $_.Port -lt 10000 -or $_.Port -gt 10200}).Count -ne 0 -or
        @($rtp.Port | Sort-Object -Unique).Count -ne 201) {
        throw 'Unexpected mixed desk lab mappings; HTTPS and optional carrier TLS must stay loopback, WSS/desk/RTP on the exact private media address.'
    }
    return $address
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
    if (($RemotePhones -and $MixedDesk) -or ($MixedCarrier -and -not $MixedDesk)) { throw 'Choose only one explicit private lab profile.' }
    $composeArgs = @()
    if ($EnvFile) {
        if (-not (Test-Path -LiteralPath $EnvFile -PathType Leaf)) { throw 'Specified environment file does not exist.' }
        $composeArgs += @('--env-file',$EnvFile)
    }
    if ($ProjectName) { $composeArgs += @('--project-name',$ProjectName) }
    if ($RemotePhones) {
        if ([string]::IsNullOrWhiteSpace($ProjectName) -or $ProjectName -eq 'pbx') { throw 'Choose an explicit separate remote-phone lab project with -ProjectName.' }
        if ([string]::IsNullOrWhiteSpace($VpnInterfaceAlias)) { throw 'Provide the exact host VPN adapter alias using -VpnInterfaceAlias.' }
        $composeArgs += @('-f','compose.yaml','-f','compose.secure.yaml','-f','compose.remote-phone.yaml')
    }
    if ($MixedDesk) {
        if ([string]::IsNullOrWhiteSpace($ProjectName) -or $ProjectName -eq 'pbx' -or -not $EnvFile) { throw 'Choose an explicit separate mixed-desk lab project and environment file.' }
        if ([string]::IsNullOrWhiteSpace($MediaInterfaceAlias)) { throw 'Provide the exact private media adapter alias using -MediaInterfaceAlias.' }
        $composeArgs += @('-f','compose.yaml','-f','compose.webrtc.yaml')
        if ($MixedCarrier) { $composeArgs += @('-f','compose.webrtc-carrier.yaml') }
        $composeArgs += @('-f','compose.webrtc-desk.yaml')
    }
    $json = docker compose @composeArgs config --format json
    if ($LASTEXITCODE -ne 0) { throw 'Compose configuration invalid. Initialize .env privately or use install.ps1.' }
    # Resolved configuration may contain secrets; never print it.
    $config = ($json -join "`n") | ConvertFrom-Json
    if ($RemotePhones) {
        $vpnAddress = Test-PbxRemotePhoneConfig $config
        $adapterAddresses = @(Get-NetIPAddress -AddressFamily IPv4 -InterfaceAlias $VpnInterfaceAlias -AddressState Preferred | Select-Object -ExpandProperty IPAddress)
        if ($vpnAddress -notin $adapterAddresses) { throw 'The exact remote phone bind IP is not assigned to the selected VPN adapter.' }
        Write-Host 'Private VPN adapter address and exact lab bindings verified. Review firewall and remote negative tests before enabling network access.'
    }
    if ($MixedDesk) {
        $mediaAddress = Test-PbxMixedDeskConfig $config ([bool]$MixedCarrier)
        $adapterAddresses = @(Get-NetIPAddress -AddressFamily IPv4 -InterfaceAlias $MediaInterfaceAlias -AddressState Preferred | Select-Object -ExpandProperty IPAddress)
        if ($mediaAddress -notin $adapterAddresses) { throw 'The exact private media bind IP is not assigned to the selected adapter.' }
        Write-Host 'Private media adapter address and exact encrypted mixed lab bindings verified. Independently review firewall, certificates and actual media.'
    }
    $expected = @(Get-PbxPublishedPorts $config)
    $existing = @()
    foreach ($service in @($expected.Service | Sort-Object -Unique)) {
        $ids = @(docker compose @composeArgs ps --status running -q $service)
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
