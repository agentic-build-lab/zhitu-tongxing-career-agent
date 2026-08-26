[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$candidateRoot = [IO.Path]::GetFullPath("D:\ChatGPT\求职者系统").TrimEnd("\")
$customerRoot = [IO.Path]::GetFullPath("D:\ChatGPT\自动化客服系统").TrimEnd("\")
$archiveRoot = [IO.Path]::GetFullPath(
    "D:\ChatGPT\_migration\shared_product_archives"
).TrimEnd("\")
$customerLegacyOutputs = Join-Path $customerRoot "outputs\legacy_deliveries"
$customerVideos = Join-Path $customerRoot "videos"
New-Item -ItemType Directory -Path $customerLegacyOutputs,$customerVideos,$archiveRoot -Force |
    Out-Null

$customerOutputFiles = @(
    Get-ChildItem -LiteralPath (Join-Path $candidateRoot "outputs") -Force -File |
        Where-Object {
            $_.Name -match "^(?i)(customer_service|korean_fandom_customer_service)"
        }
)
foreach ($file in $customerOutputFiles) {
    $source = [IO.Path]::GetFullPath($file.FullName)
    if (-not $source.StartsWith($candidateRoot + "\outputs\", [StringComparison]::OrdinalIgnoreCase)) {
        throw "客服交付物来源超出求职者输出目录：$source"
    }
    $destination = [IO.Path]::GetFullPath((Join-Path $customerLegacyOutputs $file.Name))
    if (-not $destination.StartsWith($customerRoot + "\", [StringComparison]::OrdinalIgnoreCase)) {
        throw "客服交付物目标超出客服工作区：$destination"
    }
    if (Test-Path -LiteralPath $destination) {
        throw "客服交付物目标已存在，停止覆盖：$destination"
    }
    Move-Item -LiteralPath $source -Destination $destination
}

$customerVideoSources = @(
    "D:\ChatGPT\求职者系统\videos\ai-sales-advisor-intro",
    "D:\ChatGPT\求职者系统\videos\ai_sales_advisor_intro_landscape"
)
$movedVideoDirectories = @()
foreach ($sourcePath in $customerVideoSources) {
    if (-not (Test-Path -LiteralPath $sourcePath)) { continue }
    $source = [IO.Path]::GetFullPath($sourcePath)
    if (-not $source.StartsWith($candidateRoot + "\videos\", [StringComparison]::OrdinalIgnoreCase)) {
        throw "客服视频来源超出求职者视频目录：$source"
    }
    $sourceItem = Get-Item -LiteralPath $source -Force
    if ($sourceItem.Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw "拒绝移动目录联接：$source"
    }
    $destination = [IO.Path]::GetFullPath((Join-Path $customerVideos $sourceItem.Name))
    if (Test-Path -LiteralPath $destination) {
        throw "客服视频目标已存在，停止覆盖：$destination"
    }
    Move-Item -LiteralPath $source -Destination $destination
    $movedVideoDirectories += $destination
}

$sharedArchives = @(
    [pscustomobject]@{
        Source = "D:\ChatGPT\求职者系统\videos\ai-career-suite-showcase"
        Name = "ai-career-suite-showcase"
    },
    [pscustomobject]@{
        Source = "D:\ChatGPT\求职者系统\output\ux_review_20260818"
        Name = "ux_review_20260818"
    }
)
$movedSharedArchives = @()
foreach ($entry in $sharedArchives) {
    if (-not (Test-Path -LiteralPath $entry.Source)) { continue }
    $source = [IO.Path]::GetFullPath($entry.Source)
    if (-not $source.StartsWith($candidateRoot + "\", [StringComparison]::OrdinalIgnoreCase)) {
        throw "共享归档来源超出求职者工作区：$source"
    }
    $sourceItem = Get-Item -LiteralPath $source -Force
    if ($sourceItem.Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw "拒绝移动目录联接：$source"
    }
    $destination = [IO.Path]::GetFullPath((Join-Path $archiveRoot $entry.Name))
    if (Test-Path -LiteralPath $destination) {
        throw "共享归档目标已存在，停止覆盖：$destination"
    }
    Move-Item -LiteralPath $source -Destination $destination
    $movedSharedArchives += $destination
}

$customerShortcutNames = @(
    "AI 自动化客服系统.lnk",
    "韩语追星课程智能顾问.lnk",
    "真答 AI 智能销售顾问.lnk",
    "ai_customer_service_lab.lnk"
)
$candidateShortcutBackupRoot = Join-Path $candidateRoot "outputs\shortcut_backups"
$obsoleteCustomerShortcutBackups = @(
    Get-ChildItem -LiteralPath $candidateShortcutBackupRoot -Recurse -File -Force |
        Where-Object { $_.Name -in $customerShortcutNames }
)
foreach ($file in $obsoleteCustomerShortcutBackups) {
    $fullPath = [IO.Path]::GetFullPath($file.FullName)
    if (-not $fullPath.StartsWith($candidateShortcutBackupRoot + "\", [StringComparison]::OrdinalIgnoreCase)) {
        throw "快捷方式备份超出允许清理范围：$fullPath"
    }
    [IO.File]::Delete($fullPath)
}

[ordered]@{
    customerOutputFilesMoved = $customerOutputFiles.Count
    customerOutputDirectory = $customerLegacyOutputs
    customerVideoDirectoriesMoved = $movedVideoDirectories
    sharedArchivesMoved = $movedSharedArchives
    obsoleteCustomerShortcutBackupsDeleted = $obsoleteCustomerShortcutBackups.Count
} | ConvertTo-Json -Depth 4
