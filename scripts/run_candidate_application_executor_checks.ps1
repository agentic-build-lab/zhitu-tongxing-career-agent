[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$repositoryRoot = Split-Path -Parent $PSScriptRoot
$executorPython = Join-Path $repositoryRoot "work/candidate_application_executor/.venv/Scripts/python.exe"

if (-not (Test-Path $executorPython)) {
    throw "Executor environment is missing. Run bootstrap_candidate_application_executor.ps1 first."
}

Push-Location $repositoryRoot
try {
    & $executorPython -m pytest `
        packages/candidate_platform_plugins/tests `
        services/candidate_application_executor/tests `
        -q
    if ($LASTEXITCODE -ne 0) {
        throw "Candidate executor tests failed."
    }

    & $executorPython -m compileall -q `
        packages/candidate_platform_plugins/src `
        services/candidate_application_executor/src
    if ($LASTEXITCODE -ne 0) {
        throw "Candidate executor compile check failed."
    }

    Write-Host "Candidate executor checks passed."
}
finally {
    Pop-Location
}
