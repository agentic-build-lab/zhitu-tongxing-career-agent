[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$workRoot = [IO.Path]::GetFullPath("D:\ChatGPT\求职者系统\work").TrimEnd("\")
$candidateTmpRoot = [IO.Path]::GetFullPath("D:\ChatGPT\求职者系统\tmp").TrimEnd("\")
$migrationRoot = [IO.Path]::GetFullPath("D:\ChatGPT\_migration").TrimEnd("\")

$workTargets = @(
    Get-ChildItem -LiteralPath $workRoot -Force | Where-Object {
        $_.Name -match "(?i)(customer_service|korean_fandom|(^|_)4318(_|\.|$))" -or
        $_.Name -match "^(pytest_(recruiter|recruitment)|hr_)" -or
        $_.Name -in @(
            "frontend_surface_isolation",
            "candidate_final_static_gate_20260801_t011_v1",
            "pycache",
            "__pycache__"
        )
    }
)
$candidateTmpTargets = @(
    "D:\ChatGPT\求职者系统\tmp\recruiter_showcase_review",
    "D:\ChatGPT\求职者系统\tmp\recruiter_visual_review_20260818",
    "D:\ChatGPT\求职者系统\tmp\migration_validation\pytest_recruiter"
) | Where-Object { Test-Path -LiteralPath $_ }
$migrationTargets = @(
    "D:\ChatGPT\_migration\candidate_extracted_products_backup_20260819_1735",
    "D:\ChatGPT\_migration\original_recruiter_task_workspace_metadata"
) | Where-Object { Test-Path -LiteralPath $_ }
$recursiveTargets = @($workTargets | ForEach-Object { $_.FullName }) +
    @($candidateTmpTargets) +
    @($migrationTargets)

$deleted = @()
foreach ($path in $recursiveTargets) {
    $fullPath = [IO.Path]::GetFullPath($path)
    $allowed =
        $fullPath.StartsWith($workRoot + "\", [StringComparison]::OrdinalIgnoreCase) -or
        $fullPath.StartsWith($candidateTmpRoot + "\", [StringComparison]::OrdinalIgnoreCase) -or
        $fullPath.StartsWith($migrationRoot + "\", [StringComparison]::OrdinalIgnoreCase)
    if (-not $allowed) { throw "拒绝清理范围外路径：$fullPath" }

    $item = Get-Item -LiteralPath $fullPath -Force
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw "递归清理目标不能是目录联接：$fullPath"
    }
    if ($item.PSIsContainer) {
        Get-ChildItem -LiteralPath $fullPath -Recurse -File -Force |
            ForEach-Object {
                if ($_.IsReadOnly) { $_.IsReadOnly = $false }
            }
        [IO.Directory]::Delete($fullPath, $true)
    } else {
        [IO.File]::Delete($fullPath)
    }
    $deleted += $fullPath
}

$junctions = @(
    [pscustomobject]@{
        Path = "D:\ChatGPT\求职者系统运行数据"
        ExpectedTarget = "D:\ChatGPT\candidate_system_data"
    },
    [pscustomobject]@{
        Path = "D:\ChatGPT\_migration\recruiter_data_alias_backup_20260819_1715"
        ExpectedTarget = "D:\ChatGPT\candidate_system_data"
    },
    [pscustomobject]@{
        Path = "D:\ChatGPT\_migration\recruiter_source_alias_backup_20260819_1715"
        ExpectedTarget = "D:\ChatGPT\求职者系统"
    }
)
$deletedJunctions = @()
foreach ($junction in $junctions) {
    if (-not (Test-Path -LiteralPath $junction.Path)) { continue }
    $item = Get-Item -LiteralPath $junction.Path -Force
    if (
        $item.LinkType -ne "Junction" -or
        ($item.Target -join "") -ne $junction.ExpectedTarget
    ) {
        throw "目录联接目标与预期不符：$($junction.Path)"
    }
    [IO.Directory]::Delete([IO.Path]::GetFullPath($junction.Path), $false)
    $deletedJunctions += $junction.Path
}

[ordered]@{
    deletedTargetCount = $deleted.Count
    deletedJunctions = $deletedJunctions
    candidateDataStillExists = Test-Path -LiteralPath "D:\ChatGPT\candidate_system_data"
    recruiterDataStillExists = Test-Path -LiteralPath "D:\ChatGPT\招聘者助手运行数据"
    customerDataStillExists = Test-Path -LiteralPath "D:\ChatGPT\自动化客服系统\work\customer_service_workspaces"
} | ConvertTo-Json -Depth 4
