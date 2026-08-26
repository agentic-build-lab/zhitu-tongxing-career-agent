[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$repositoryRoot = Split-Path -Parent $PSScriptRoot
$projectPython = Join-Path $repositoryRoot "work/.venv/Scripts/python.exe"
$executorPython = Join-Path $repositoryRoot "work/candidate_application_executor/.venv/Scripts/python.exe"
$frontendRoot = Join-Path $repositoryRoot "apps/desktop_reply_agent/web_frontend"
$previousPythonCachePrefix = $env:PYTHONPYCACHEPREFIX
$env:PYTHONPYCACHEPREFIX = Join-Path $repositoryRoot "work/pycache/candidate_gate"

if (-not (Test-Path $projectPython)) {
    throw "Project environment is missing. Run bootstrap_project.ps1 first."
}
if (-not (Test-Path $executorPython)) {
    throw "Executor environment is missing. Run bootstrap_candidate_application_executor.ps1 first."
}

Push-Location $repositoryRoot
try {
    & $projectPython -m pytest `
        apps/desktop_reply_agent/tests `
        apps/career_agent_api/tests `
        apps/career_agent_mcp/tests `
        apps/career_agent_evals/tests `
        scripts/test_create_candidate_release_snapshot.py `
        -q `
        -p no:cacheprovider `
        --basetemp work/pytest_candidate_project_gate
    if ($LASTEXITCODE -ne 0) {
        throw "Candidate project tests failed."
    }

    & $executorPython -m pytest `
        packages/candidate_platform_plugins/tests `
        services/candidate_application_executor/tests `
        -q `
        -p no:cacheprovider `
        --basetemp work/pytest_candidate_executor_gate
    if ($LASTEXITCODE -ne 0) {
        throw "Candidate executor tests failed."
    }

    Get-ChildItem "apps/browser_companion_extension/tests" -Filter "*.mjs" |
        ForEach-Object {
            & node $_.FullName
            if ($LASTEXITCODE -ne 0) {
                throw "Browser companion test failed: $($_.Name)"
            }
        }

    Push-Location $frontendRoot
    try {
        & npm.cmd run build
        if ($LASTEXITCODE -ne 0) {
            throw "Candidate web frontend build failed."
        }
    }
    finally {
        Pop-Location
    }

    & $projectPython -m compileall -q `
        apps/desktop_reply_agent/src `
        apps/career_agent_api/src `
        apps/career_agent_mcp/src `
        apps/career_agent_evals/src `
        packages/candidate_platform_plugins/src
    if ($LASTEXITCODE -ne 0) {
        throw "Candidate desktop compile check failed."
    }

    & $executorPython -m compileall -q `
        services/candidate_application_executor/src
    if ($LASTEXITCODE -ne 0) {
        throw "Candidate executor compile check failed."
    }

    Write-Host "All candidate automation checks passed."
}
finally {
    Pop-Location
    if ($null -eq $previousPythonCachePrefix) {
        Remove-Item Env:PYTHONPYCACHEPREFIX -ErrorAction SilentlyContinue
    }
    else {
        $env:PYTHONPYCACHEPREFIX = $previousPythonCachePrefix
    }
}
