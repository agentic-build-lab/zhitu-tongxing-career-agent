[CmdletBinding()]
param(
    [ValidateSet("status", "configure", "doctor", "audit-session", "login", "login-part-time", "arm", "disarm", "dry-run", "run")]
    [string]$Command = "status",
    [string]$ConfigPath = "config/zhilian_auto_apply.json",
    [string]$Confirmation = "",
    [ValidateSet("", "zhilian_candidate", "zhilian_candidate_part_time")]
    [string]$ProfileId = "",
    [ValidateRange(1, 500)]
    [int]$Limit = 100
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$repositoryRoot = Split-Path -Parent $PSScriptRoot
$projectPython = Join-Path $repositoryRoot "work/.venv/Scripts/python.exe"

if (-not (Test-Path -LiteralPath $projectPython -PathType Leaf)) {
    throw "Project environment is missing. Run bootstrap_project.ps1 first."
}

$arguments = @(
    "-m",
    "desktop_reply_agent.zhilian_auto_apply_cli",
    $Command
)
$effectiveProfileId = $ProfileId
if (-not $effectiveProfileId) {
    $effectiveProfileId = if ($Command -eq "login-part-time") {
        "zhilian_candidate_part_time"
    }
    else {
        "zhilian_candidate"
    }
}
$arguments += @("--profile-id", $effectiveProfileId)
if ($Command -in @("configure", "doctor", "audit-session", "arm", "dry-run", "run")) {
    $resolvedConfig = Join-Path $repositoryRoot $ConfigPath
    if (-not (Test-Path -LiteralPath $resolvedConfig -PathType Leaf)) {
        throw "Zhilian auto-apply config is missing: $resolvedConfig"
    }
    $arguments += @("--config", $resolvedConfig)
}
if ($Command -eq "arm") {
    $arguments += @("--confirm", $Confirmation)
}
if ($Command -eq "status") {
    $arguments += @("--limit", "$Limit")
}

Push-Location $repositoryRoot
try {
    & $projectPython @arguments
    $exitCode = $LASTEXITCODE
}
finally {
    Pop-Location
}

if ($exitCode -ne 0) {
    [Console]::Error.WriteLine(
        "Zhilian auto-apply command failed: $Command (exit $exitCode)"
    )
    exit $exitCode
}
