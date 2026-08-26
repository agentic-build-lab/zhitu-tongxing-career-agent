[CmdletBinding()]
param(
    [string]$V2rayNRoot = "",
    [string[]]$RequiredDomains = @(
        "zhipin.com",
        "bosszhipin.com",
        "kanzhun.com",
        "geetest.com",
        "geevisit.com",
        "zhaopin.com",
        "zhaopin.cn",
        "liepin.com",
        "lagou.com",
        "51job.com",
        "51jobcdn.com",
        "glrcw.com",
        "maimai.cn",
        "yingjiesheng.com",
        "shixiseng.com",
        "jobui.com"
    ),
    [switch]$RequireActiveEvidence
)

$ErrorActionPreference = "Stop"

if (-not $V2rayNRoot) {
    $v2rayProcess = Get-CimInstance Win32_Process |
        Where-Object { $_.Name -eq "v2rayN.exe" } |
        Select-Object -First 1
    if (-not $v2rayProcess -or -not $v2rayProcess.ExecutablePath) {
        throw "v2rayN is not running and V2rayNRoot was not supplied."
    }
    $V2rayNRoot = Split-Path -Parent $v2rayProcess.ExecutablePath
}

$resolvedRoot = (Resolve-Path -LiteralPath $V2rayNRoot).Path
$runtimeConfigPath = Join-Path $resolvedRoot "binConfigs\config.json"
if (-not (Test-Path -LiteralPath $runtimeConfigPath -PathType Leaf)) {
    throw "Active sing-box config was not found under the selected v2rayN root."
}

$config = Get-Content -Raw -LiteralPath $runtimeConfigPath | ConvertFrom-Json
$rules = @($config.route.rules)
$normalizedRequired = @($RequiredDomains | ForEach-Object {
    $_.Trim().TrimStart(".").ToLowerInvariant()
} | Where-Object { $_ } | Select-Object -Unique)

$directRuleIndexes = @{}
for ($index = 0; $index -lt $rules.Count; $index++) {
    $rule = $rules[$index]
    if ($rule.outbound -ne "direct") {
        continue
    }
    $suffixes = @($rule.domain_suffix | ForEach-Object {
        [string]$_
    })
    foreach ($suffix in $suffixes) {
        $normalized = $suffix.Trim().TrimStart(".").ToLowerInvariant()
        if ($normalizedRequired -contains $normalized) {
            $directRuleIndexes[$normalized] = $index
        }
    }
}

$proxyCatchAllIndex = $null
for ($index = 0; $index -lt $rules.Count; $index++) {
    $rule = $rules[$index]
    if ($rule.outbound -ne "proxy") {
        continue
    }
    $ranges = @($rule.port_range | ForEach-Object { [string]$_ })
    if ($ranges -contains "0:65535" -or $ranges -contains "0-65535") {
        $proxyCatchAllIndex = $index
        break
    }
}

$missingDomains = @($normalizedRequired | Where-Object {
    -not $directRuleIndexes.ContainsKey($_)
})
$lateDomains = @()
if ($null -ne $proxyCatchAllIndex) {
    $lateDomains = @($normalizedRequired | Where-Object {
        $directRuleIndexes.ContainsKey($_) -and
        $directRuleIndexes[$_] -gt $proxyCatchAllIndex
    })
}

$controller = [string]$config.experimental.clash_api.external_controller
$activeConnections = @()
$connectionAuditAvailable = $false
if ($controller) {
    try {
        $connectionPayload = Invoke-RestMethod -Uri "http://$controller/connections" -Method Get -TimeoutSec 5
        $connectionAuditAvailable = $true
        foreach ($connection in @($connectionPayload.connections)) {
            $hostName = ([string]$connection.metadata.host).Trim().ToLowerInvariant()
            if (-not $hostName) {
                continue
            }
            $matchedDomain = $normalizedRequired | Where-Object {
                $hostName -eq $_ -or $hostName.EndsWith(".$_")
            } | Select-Object -First 1
            if (-not $matchedDomain) {
                continue
            }
            $route = "unknown"
            if (@($connection.chains).Count -gt 0) {
                $route = [string]$connection.chains[0]
            }
            $activeConnections += [pscustomobject]@{
                host = $hostName
                matchedDomain = $matchedDomain
                route = $route
                rule = [string]$connection.rule
                startedAt = [string]$connection.start
            }
        }
    }
    catch {
        $connectionAuditAvailable = $false
    }
}

$routeViolations = @($activeConnections | Where-Object { $_.route -ne "direct" })
$configurationVerified = (
    $missingDomains.Count -eq 0 -and
    $lateDomains.Count -eq 0 -and
    $null -ne $proxyCatchAllIndex
)
$activeEvidenceSatisfied = (
    -not $RequireActiveEvidence -or
    ($connectionAuditAvailable -and $activeConnections.Count -gt 0)
)
$verified = (
    $configurationVerified -and
    $routeViolations.Count -eq 0 -and
    $activeEvidenceSatisfied
)

$result = [ordered]@{
    schemaVersion = 1
    checkedAt = (Get-Date).ToUniversalTime().ToString("o")
    status = if ($verified) { "completed" } else { "blocked" }
    verified = $verified
    configurationVerified = $configurationVerified
    runtimeConfigPath = $runtimeConfigPath
    requiredDomainCount = $normalizedRequired.Count
    directDomainCount = $directRuleIndexes.Count
    missingDomains = $missingDomains
    lateDomains = $lateDomains
    proxyCatchAllIndex = $proxyCatchAllIndex
    connectionAuditAvailable = $connectionAuditAvailable
    activeConnectionCount = $activeConnections.Count
    activeDirectConnectionCount = @($activeConnections | Where-Object {
        $_.route -eq "direct"
    }).Count
    routeViolationCount = $routeViolations.Count
    activeConnections = $activeConnections
    boundary = "Configuration proof covers the listed domains. Active evidence covers only connections present at check time. Login, CAPTCHA and platform actions still require the normal user and status gates."
}

$result | ConvertTo-Json -Depth 8
if (-not $verified) {
    exit 2
}
