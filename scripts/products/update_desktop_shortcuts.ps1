[CmdletBinding()]
param(
    [string]$DesktopPath = [Environment]::GetFolderPath("Desktop"),
    [string]$BackupRoot
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$repositoryRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$powershellPath = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
$repositoryIcon = Join-Path $repositoryRoot "assets\branding\zhitu-tongxing-app-icon.ico"

if ([string]::IsNullOrWhiteSpace($BackupRoot)) {
    $stamp = Get-Date -Format "yyyyMMdd_HHmmss"
    $BackupRoot = Join-Path $repositoryRoot "outputs\shortcut_backups\$stamp"
}

$resolvedRepositoryRoot = [IO.Path]::GetFullPath($repositoryRoot).TrimEnd("\")
$resolvedBackupRoot = [IO.Path]::GetFullPath($BackupRoot)
if (-not $resolvedBackupRoot.StartsWith($resolvedRepositoryRoot + "\", [StringComparison]::OrdinalIgnoreCase)) {
    throw "Shortcut backups must remain inside the repository outputs directory."
}

$products = @(
    @{ Name = "职途同行.lnk"; Launcher = "scripts\products\open_candidate_workspace.ps1" }
)

$existing = @($products | Where-Object { Test-Path -LiteralPath (Join-Path $DesktopPath $_.Name) -PathType Leaf })
if ($existing.Count -eq 0) { throw "No managed desktop shortcuts were found in $DesktopPath" }

New-Item -ItemType Directory -Path $resolvedBackupRoot -Force | Out-Null
$shell = New-Object -ComObject WScript.Shell
$results = @()

foreach ($product in $existing) {
    $shortcutPath = Join-Path $DesktopPath $product.Name
    $launcherPath = Join-Path $repositoryRoot $product.Launcher
    if (-not (Test-Path -LiteralPath $launcherPath -PathType Leaf)) {
        throw "Stable launcher is missing: $launcherPath"
    }

    Copy-Item -LiteralPath $shortcutPath -Destination (Join-Path $resolvedBackupRoot $product.Name)
    $shortcut = $shell.CreateShortcut($shortcutPath)
    $preservedIcon = if (Test-Path -LiteralPath $repositoryIcon -PathType Leaf) {
        "$repositoryIcon,0"
    } else {
        "$powershellPath,0"
    }
    $shortcut.TargetPath = $powershellPath
    $shortcut.Arguments = "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$launcherPath`""
    $shortcut.WorkingDirectory = $repositoryRoot
    if (-not [string]::IsNullOrWhiteSpace($preservedIcon)) { $shortcut.IconLocation = $preservedIcon }
    $shortcut.Save()

    $verified = $shell.CreateShortcut($shortcutPath)
    $results += [pscustomobject]@{
        name = $product.Name
        launcher = $launcherPath
        target = $verified.TargetPath
        arguments = $verified.Arguments
        backup = Join-Path $resolvedBackupRoot $product.Name
        verified = (
            $verified.TargetPath -eq $powershellPath -and
            $verified.Arguments -like "*$launcherPath*" -and
            (Test-Path -LiteralPath (Join-Path $resolvedBackupRoot $product.Name) -PathType Leaf)
        )
    }
}

[pscustomobject]@{
    backupDirectory = $resolvedBackupRoot
    updatedCount = $results.Count
    shortcuts = $results
} | ConvertTo-Json -Depth 5
