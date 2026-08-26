[CmdletBinding()]
param(
    [string]$PythonLauncher = "py",
    [string]$PythonVersion = "3.12"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$repositoryRoot = Split-Path -Parent $PSScriptRoot
$virtualEnvironment = Join-Path $repositoryRoot "work/.venv"
$pythonExecutable = Join-Path $virtualEnvironment "Scripts/python.exe"
$constraints = Join-Path $repositoryRoot "requirements/quality_constraints.txt"
$pipCache = Join-Path $repositoryRoot "work/pip_cache"
$temporaryRoot = Join-Path $repositoryRoot "work/temp"

function New-ProjectPythonEnvironment {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Launcher,
        [Parameter(Mandatory = $true)]
        [string]$Version,
        [Parameter(Mandatory = $true)]
        [string]$Destination
    )

    $launcherName = [System.IO.Path]::GetFileNameWithoutExtension($Launcher)
    if ($launcherName -eq "py") {
        & $Launcher "-$Version" -m venv $Destination
    }
    else {
        & $Launcher -m venv $Destination
    }
    if ($LASTEXITCODE -ne 0) {
        throw "Unable to create project virtual environment"
    }
}

if (-not (Test-Path $pythonExecutable)) {
    New-ProjectPythonEnvironment `
        -Launcher $PythonLauncher `
        -Version $PythonVersion `
        -Destination $virtualEnvironment
}

New-Item -ItemType Directory -Force -Path $pipCache, $temporaryRoot | Out-Null
$previousPipCache = $env:PIP_CACHE_DIR
$previousTemp = $env:TEMP
$previousTmp = $env:TMP
$env:PIP_CACHE_DIR = $pipCache
$env:TEMP = $temporaryRoot
$env:TMP = $temporaryRoot

try {
    & $pythonExecutable -m pip install --upgrade pip
    if ($LASTEXITCODE -ne 0) { throw "Unable to upgrade pip" }

    & $pythonExecutable -m pip install -c $constraints `
        -e "$repositoryRoot/packages/candidate_platform_plugins[dev]" `
        -e "$repositoryRoot/apps/desktop_reply_agent[desktop,dev]" `
        -e "$repositoryRoot/apps/browser_companion_native_host[dev]" `
        -e "$repositoryRoot/apps/career_agent_api[dev]" `
        -e "$repositoryRoot/apps/career_agent_mcp[dev]" `
        -e "$repositoryRoot/apps/career_agent_evals[dev]"
    if ($LASTEXITCODE -ne 0) { throw "Unable to install project packages" }
}
finally {
    $env:PIP_CACHE_DIR = $previousPipCache
    $env:TEMP = $previousTemp
    $env:TMP = $previousTmp
}

Write-Host "Project environment is ready: $pythonExecutable"
