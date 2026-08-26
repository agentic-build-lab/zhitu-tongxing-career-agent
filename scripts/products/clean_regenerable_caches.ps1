[CmdletBinding()]
param([switch]$Execute)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$repositoryRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$resolvedRoot = [IO.Path]::GetFullPath($repositoryRoot).TrimEnd("\")
$allowedRoots = @("apps", "packages", "services", "scripts") | ForEach-Object {
    [IO.Path]::GetFullPath((Join-Path $repositoryRoot $_)).TrimEnd("\")
}
$allowedNames = @("__pycache__", ".pytest_cache", ".ruff_cache")

$relativeFiles = @(& rg --files -uuu `
    -g "**/__pycache__/**" `
    -g "**/.pytest_cache/**" `
    -g "**/.ruff_cache/**" `
    -g "!**/node_modules/**" `
    -g "!work/**" `
    -g "!outputs/**" `
    -g "!.git/**" `
    apps packages services scripts 2>$null)

$targets = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
foreach ($relativeFile in $relativeFiles) {
    $fullPath = [IO.Path]::GetFullPath((Join-Path $repositoryRoot $relativeFile))
    foreach ($allowedName in $allowedNames) {
        $needle = "\$allowedName\"
        $index = $fullPath.IndexOf($needle, [StringComparison]::OrdinalIgnoreCase)
        if ($index -ge 0) {
            [void]$targets.Add($fullPath.Substring(0, $index + $needle.Length - 1))
            break
        }
    }
}

foreach ($rootCache in @(".pytest_cache", ".ruff_cache")) {
    $candidate = Join-Path $repositoryRoot $rootCache
    if (Test-Path -LiteralPath $candidate -PathType Container) { [void]$targets.Add([IO.Path]::GetFullPath($candidate)) }
}

$rows = @()
foreach ($target in @($targets | Sort-Object Length -Descending)) {
    $resolvedTarget = [IO.Path]::GetFullPath($target).TrimEnd("\")
    $leafName = Split-Path -Leaf $resolvedTarget
    $insideAllowedSource = @($allowedRoots | Where-Object {
        $resolvedTarget.StartsWith($_ + "\", [StringComparison]::OrdinalIgnoreCase)
    }).Count -gt 0
    $isExactRootCache = (
        (Split-Path -Parent $resolvedTarget) -eq $resolvedRoot -and
        $allowedNames -contains $leafName
    )
    if (($allowedNames -notcontains $leafName) -or (-not ($insideAllowedSource -or $isExactRootCache))) {
        throw "Refusing to clean a path outside the cache allowlist: $resolvedTarget"
    }

    if (-not (Test-Path -LiteralPath $resolvedTarget -PathType Container)) { continue }
    $bytes = [int64]((Get-ChildItem -LiteralPath $resolvedTarget -File -Recurse -Force | Measure-Object Length -Sum).Sum)
    if ($Execute) { Remove-Item -LiteralPath $resolvedTarget -Recurse -Force }
    $rows += [pscustomobject]@{ path = $resolvedTarget; bytes = $bytes; removed = [bool]$Execute }
}

[pscustomobject]@{
    mode = $(if ($Execute) { "execute" } else { "audit" })
    targetCount = $rows.Count
    bytes = [int64](($rows.bytes | Measure-Object -Sum).Sum)
    targets = $rows
} | ConvertTo-Json -Depth 4
