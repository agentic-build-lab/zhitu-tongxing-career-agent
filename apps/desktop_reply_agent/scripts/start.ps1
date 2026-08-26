$ErrorActionPreference = "Stop"

$appPath = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$workspacePath = (Resolve-Path (Join-Path $appPath "..\..")).Path
$launcherPath = Join-Path $workspacePath "work\.venv\Scripts\desktop-reply-agent.exe"

if (-not (Test-Path -LiteralPath $launcherPath)) {
    throw "Not installed. Run scripts\install.ps1 first."
}

& $launcherPath
