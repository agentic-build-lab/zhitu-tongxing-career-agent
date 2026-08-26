[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$repositoryRoot = Split-Path -Parent $PSScriptRoot
$projectPython = Join-Path $repositoryRoot "work/.venv/Scripts/python.exe"

if (-not (Test-Path $projectPython)) {
    throw "Project environment is missing. Run bootstrap_project.ps1 first."
}

Push-Location $repositoryRoot
try {
    & $projectPython -m desktop_reply_agent.candidate_automation_cli doctor
    if ($LASTEXITCODE -ne 0) {
        throw "Candidate automation readiness check failed."
    }
}
finally {
    Pop-Location
}
