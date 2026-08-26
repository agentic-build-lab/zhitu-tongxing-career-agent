[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("validate-request", "run-preview", "run-review-session", "run-auto")]
    [string]$Command,
    [Parameter(Mandatory = $true)]
    [string]$RequestFile,
    [string]$OutputFile = "work/candidate_application_executor/latest_preview_result.json"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$repositoryRoot = Split-Path -Parent $PSScriptRoot
$executorPython = Join-Path $repositoryRoot "work/candidate_application_executor/.venv/Scripts/python.exe"
$requestCandidate = if ([System.IO.Path]::IsPathRooted($RequestFile)) {
    $RequestFile
}
else {
    Join-Path $repositoryRoot $RequestFile
}
$requestPath = [System.IO.Path]::GetFullPath($requestCandidate)

if (-not (Test-Path $executorPython)) {
    throw "Executor environment is missing. Run scripts/bootstrap_candidate_application_executor.ps1 first."
}
if (-not (Test-Path $requestPath)) {
    throw "Executor request does not exist: $requestPath"
}

$arguments = @("-m", "candidate_application_executor.cli", $Command, $requestPath)
if ($Command -in @("run-preview", "run-review-session", "run-auto")) {
    $outputCandidate = if ([System.IO.Path]::IsPathRooted($OutputFile)) {
        $OutputFile
    }
    else {
        Join-Path $repositoryRoot $OutputFile
    }
    $outputPath = [System.IO.Path]::GetFullPath($outputCandidate)
    $arguments += @("--output", $outputPath)
}

Push-Location $repositoryRoot
try {
    & $executorPython @arguments
    exit $LASTEXITCODE
}
finally {
    Pop-Location
}
