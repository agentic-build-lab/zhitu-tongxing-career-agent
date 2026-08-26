param(
    [string]$PythonPath = "",
    [string]$OutputDirectory = ""
)

$ErrorActionPreference = "Stop"
$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..\..")).Path
$HostRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
if (-not $PythonPath) {
    $PythonPath = Join-Path $ProjectRoot "work\.venv\Scripts\python.exe"
}
if (-not $OutputDirectory) {
    $OutputDirectory = Join-Path $ProjectRoot "outputs\browser_companion_native_host"
}

New-Item -ItemType Directory -Force -Path $OutputDirectory | Out-Null
& $PythonPath -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --name browser_companion_native_host `
    --paths (Join-Path $HostRoot "src") `
    --distpath $OutputDirectory `
    --workpath (Join-Path $ProjectRoot "work\pyinstaller_native_host") `
    --specpath (Join-Path $ProjectRoot "work") `
    (Join-Path $HostRoot "native_host_entry.py")

if ($LASTEXITCODE -ne 0) {
    throw "Native Messaging宿主构建失败"
}
