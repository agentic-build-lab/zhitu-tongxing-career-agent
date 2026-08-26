$ErrorActionPreference = "Stop"

$appPath = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$workspacePath = (Resolve-Path (Join-Path $appPath "..\..")).Path
$virtualEnvironmentPath = Join-Path $workspacePath "work\.venv"
$pythonPath = Join-Path $virtualEnvironmentPath "Scripts\python.exe"

if (-not (Test-Path -LiteralPath $pythonPath)) {
    python -m venv $virtualEnvironmentPath
}

& $pythonPath -m pip install --upgrade pip
& $pythonPath -m pip install -e ("{0}[desktop,dev]" -f $appPath)

Write-Host "Installation complete. Run:"
Write-Host (Join-Path $appPath "scripts\start.ps1")
