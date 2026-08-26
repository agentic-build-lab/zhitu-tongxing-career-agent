[CmdletBinding()]
param(
    [string]$PythonLauncher = "py",
    [string]$PythonVersion = "3.12"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$repositoryRoot = Split-Path -Parent $PSScriptRoot
$executorEnvironment = Join-Path $repositoryRoot "work/candidate_application_executor/.venv"
$executorPython = Join-Path $executorEnvironment "Scripts/python.exe"

function New-CandidateExecutorPythonEnvironment {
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
        throw "Unable to create the candidate executor virtual environment."
    }
}

if (-not (Test-Path $executorPython)) {
    New-CandidateExecutorPythonEnvironment `
        -Launcher $PythonLauncher `
        -Version $PythonVersion `
        -Destination $executorEnvironment
}

& $executorPython -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) {
    throw "Unable to upgrade pip in the candidate executor environment."
}

& $executorPython -m pip install `
    -e "$repositoryRoot/packages/candidate_platform_plugins" `
    -e "$repositoryRoot/services/candidate_application_executor[dev]"
if ($LASTEXITCODE -ne 0) {
    throw "Unable to install candidate executor dependencies."
}

Write-Host "Candidate application executor is ready: $executorPython"
Write-Host "This environment is isolated from the customer system and desktop app."
