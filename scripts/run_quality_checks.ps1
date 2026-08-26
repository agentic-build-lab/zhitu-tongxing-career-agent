[CmdletBinding()]
param(
    [string]$PythonCommand = "python",
    [string]$NodeCommand = "node",
    [string]$NpmCommand = "npm.cmd",
    [string]$PytestBaseTemp = ""
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$repositoryRoot = Split-Path -Parent $PSScriptRoot
$previousPythonCachePrefix = $env:PYTHONPYCACHEPREFIX
$env:PYTHONPYCACHEPREFIX = Join-Path $repositoryRoot "work/pycache/full_quality_gate"
$qualityStamp = Get-Date -Format "yyyyMMddTHHmmssfff"
if ([string]::IsNullOrWhiteSpace($PytestBaseTemp)) {
    $PytestBaseTemp = Join-Path $repositoryRoot "work/pytest_quality_gate_$qualityStamp"
}
$releaseGateWork = Join-Path $repositoryRoot "work/candidate_release_gate_$qualityStamp"
Push-Location $repositoryRoot

try {
    Write-Host "[1/8] Verify standalone candidate workspace boundary"
    & (Join-Path $repositoryRoot "scripts/check_candidate_separation.ps1")

    Write-Host "[2/8] Run candidate Python tests"
    $desktopTests = Get-ChildItem apps/desktop_reply_agent/tests/test_*.py |
        Where-Object { $_.Name -notlike "test_hr_*" } |
        Sort-Object Name
    & $PythonCommand -m pytest `
        @($desktopTests.FullName) `
        packages/candidate_platform_plugins/tests `
        apps/browser_companion_native_host/tests `
        apps/career_agent_api/tests `
        apps/career_agent_mcp/tests `
        apps/career_agent_evals/tests `
        scripts/test_create_candidate_release_snapshot.py `
        -q `
        -p no:cacheprovider `
        --basetemp $PytestBaseTemp
    if ($LASTEXITCODE -ne 0) { throw "Python tests failed" }

    Write-Host "[3/8] Compile candidate Python sources"
    & $PythonCommand -m compileall -q `
        apps/desktop_reply_agent/src `
        packages/candidate_platform_plugins/src `
        apps/browser_companion_native_host/src `
        apps/career_agent_api/src `
        apps/career_agent_mcp/src `
        apps/career_agent_evals/src `
        scripts
    if ($LASTEXITCODE -ne 0) { throw "Python compile check failed" }

    Write-Host "[4/8] Build candidate Web frontend"
    Push-Location (Join-Path $repositoryRoot "apps/desktop_reply_agent/web_frontend")
    try {
        & $NpmCommand run build
        if ($LASTEXITCODE -ne 0) { throw "Candidate frontend build failed" }
    }
    finally {
        Pop-Location
    }

    Write-Host "[5/8] Run isolated candidate release data and recovery gate"
    & $PythonCommand scripts/run_candidate_product_release_gate.py `
        --work-directory $releaseGateWork `
        --report-directory (Join-Path $repositoryRoot "outputs")
    if ($LASTEXITCODE -ne 0) { throw "Candidate product release gate failed" }

    Write-Host "[6/8] Run browser extension checks"
    $extensionChecks = Get-ChildItem `
        apps/browser_companion_extension/tests/validate_*.mjs |
        Sort-Object Name
    foreach ($check in $extensionChecks) {
        & $NodeCommand $check.FullName
        if ($LASTEXITCODE -ne 0) { throw "Extension check failed: $($check.Name)" }
    }

    Write-Host "[7/8] Validate the Codex skill"
    & $PythonCommand scripts/validate_codex_skill.py `
        packages/codex_skills/ai-career-agent/SKILL.md
    if ($LASTEXITCODE -ne 0) { throw "Codex skill validation failed" }

    Write-Host "[8/8] Validate real MCP STDIO handshake"
    & $PythonCommand scripts/validate_mcp_handshake.py `
        --work-dir work/mcp_handshake
    if ($LASTEXITCODE -ne 0) { throw "MCP STDIO handshake failed" }

    Write-Host "All quality checks passed"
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
