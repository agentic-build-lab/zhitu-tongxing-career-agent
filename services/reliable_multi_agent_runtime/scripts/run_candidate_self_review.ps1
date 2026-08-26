[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$serviceRoot = Split-Path -Parent $PSScriptRoot
$reviewRoot = Split-Path -Parent (Split-Path -Parent $serviceRoot)
$reviewPython = Join-Path $reviewRoot "work\.venv\Scripts\python.exe"
$reviewDatabase = Join-Path $serviceRoot "work\candidate_self_review.sqlite3"
$reviewReport = Join-Path $serviceRoot "work\candidate_self_review_result.json"
$reviewTaskId = "candidate_self_review_001"
$previousPythonPath = $env:PYTHONPATH

if (-not (Test-Path -LiteralPath $reviewPython)) {
    throw "Project Python environment is missing: $reviewPython"
}

Set-Location -LiteralPath $serviceRoot
try {
    $env:PYTHONPATH = "src"
    $demoText = (& $reviewPython -m reliable_multi_agent_runtime demo `
        --db $reviewDatabase `
        --task-id $reviewTaskId | Out-String)
    if ($LASTEXITCODE -ne 0) {
        throw "Candidate self-review demo failed with exit code $LASTEXITCODE"
    }
    $demo = $demoText | ConvertFrom-Json

    $verifyText = (& $reviewPython -m reliable_multi_agent_runtime verify `
        --db $reviewDatabase `
        --task-id $reviewTaskId | Out-String)
    if ($LASTEXITCODE -ne 0) {
        throw "Candidate self-review replay failed with exit code $LASTEXITCODE"
    }
    $verification = $verifyText | ConvertFrom-Json

    $summary = [ordered]@{
        schemaVersion = 1
        executedAt = [DateTimeOffset]::UtcNow.ToString("o")
        taskId = $reviewTaskId
        status = $demo.state.status
        demoRecordCount = $demo.demo_record_count
        effectCount = $demo.effect_count
        eventCount = $demo.event_count
        replayRevision = $demo.replay_revision
        verified = $verification.verified
        terminalReason = $demo.state.terminal_reason
        executionActor = "unverified_terminal_operator"
        candidateConfirmation = "pending"
        resumeAuthorized = $false
        boundary = (
            "This local result proves only that the deterministic demo and replay ran. " +
            "It does not by itself prove candidate ownership, production capacity, " +
            "distributed exactly-once behavior, cloud HA, customer delivery, or resume truth."
        )
    }
    $json = $summary | ConvertTo-Json -Depth 6
    [System.IO.File]::WriteAllText(
        $reviewReport,
        $json + [Environment]::NewLine,
        [System.Text.UTF8Encoding]::new($false)
    )
    $json
    Write-Output "reportPath=$reviewReport"
}
finally {
    if ($null -eq $previousPythonPath) {
        Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue
    }
    else {
        $env:PYTHONPATH = $previousPythonPath
    }
}
