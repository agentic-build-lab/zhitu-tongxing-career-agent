param(
    [switch]$StatusOnly,
    [switch]$Complete
)

$ErrorActionPreference = "Stop"

if ($StatusOnly -and $Complete) {
    throw "status_only_and_complete_are_mutually_exclusive"
}

$workspaceRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
$workspaceOrigin = "http://127.0.0.1:4328"
$pythonwPath = Join-Path $workspaceRoot "work\.venv\Scripts\pythonw.exe"
$dataRoot = $env:DESKTOP_REPLY_AGENT_DATA_ROOT
if ([string]::IsNullOrWhiteSpace($dataRoot)) {
    $dataRoot = Join-Path $env:LOCALAPPDATA "desktop_reply_agent"
}
$profilePath = Join-Path $dataRoot "browser_runtime\profiles\boss_jobs"

function Test-CandidateWorkspace {
    try {
        $response = Invoke-WebRequest `
            -UseBasicParsing `
            -Uri "$workspaceOrigin/" `
            -TimeoutSec 2
        return (
            $response.StatusCode -eq 200 -and
            [string]$response.Headers["Server"] -eq "CandidateWorkspace/1.0"
        )
    }
    catch {
        return $false
    }
}

function Start-CandidateWorkspaceIfNeeded {
    if (Test-CandidateWorkspace) {
        return
    }
    if (-not (Test-Path -LiteralPath $pythonwPath -PathType Leaf)) {
        throw "candidate_workspace_runtime_not_found: $pythonwPath"
    }

    Start-Process `
        -FilePath $pythonwPath `
        -ArgumentList @("-m", "desktop_reply_agent.candidate_web_cli") `
        -WorkingDirectory $workspaceRoot `
        -WindowStyle Hidden | Out-Null

    $startupDeadline = (Get-Date).AddSeconds(20)
    while ((Get-Date) -lt $startupDeadline) {
        Start-Sleep -Milliseconds 250
        if (Test-CandidateWorkspace) {
            return
        }
    }
    throw "candidate_workspace_unavailable: $workspaceOrigin"
}

function New-CandidateWebSession {
    $webSession = New-Object Microsoft.PowerShell.Commands.WebRequestSession
    $sessionPayload = Invoke-RestMethod `
        -UseBasicParsing `
        -Method Get `
        -Uri "$workspaceOrigin/api/session" `
        -WebSession $webSession `
        -TimeoutSec 5
    $csrfToken = [string]$sessionPayload.csrfToken
    if ([string]::IsNullOrWhiteSpace($csrfToken)) {
        throw "candidate_web_csrf_token_missing"
    }
    return [pscustomobject]@{
        WebSession = $webSession
        CsrfToken = $csrfToken
    }
}

Start-CandidateWorkspaceIfNeeded
$privateSession = New-CandidateWebSession
$safetyPayload = Invoke-RestMethod `
    -UseBasicParsing `
    -Method Get `
    -Uri "$workspaceOrigin/api/boss-safety-center/workspace" `
    -WebSession $privateSession.WebSession `
    -TimeoutSec 5
$safety = $safetyPayload.data

$status = [ordered]@{
    contractVersion = "boss_owner_login_codex_entry_v2"
    workspaceReady = $true
    runtimePaused = ($safety.runtime.paused -eq $true)
    activeChannelEffective = ($safety.activeChannel.effective -eq $true)
    networkLeaseActive = ($safety.lease.active -eq $true)
    networkLeaseEntryPoint = [string]$safety.lease.entryPoint
    profilePath = $profilePath
    profileExists = (Test-Path -LiteralPath $profilePath -PathType Container)
    networkAccessPerformed = $false
    externalWritePerformed = $false
}

if ($StatusOnly) {
    [pscustomobject]$status | ConvertTo-Json -Compress -Depth 5
    exit 0
}

if ($Complete) {
    $completePayload = Invoke-RestMethod `
        -UseBasicParsing `
        -Method Post `
        -Uri "$workspaceOrigin/api/platforms/boss_jobs/login-session/complete" `
        -WebSession $privateSession.WebSession `
        -Headers @{
            "X-CSRF-Token" = $privateSession.CsrfToken
            "Origin" = $workspaceOrigin
        } `
        -ContentType "application/json" `
        -Body "{}" `
        -TimeoutSec 30
    $completeResult = $completePayload.result
    if ($completeResult.externalWritePerformed -eq $true) {
        throw "owner_login_completion_reported_external_write"
    }
    $completeOutput = [ordered]@{
        contractVersion = "boss_owner_login_codex_entry_v2"
        status = [string]$completeResult.status
        platformId = [string]$completeResult.platformId
        readOnlyRuntimeResumed = ($completeResult.readOnlyRuntimeResumed -eq $true)
        profilePath = $profilePath
        networkAccessPerformed = $false
        externalWritePerformed = $false
    }
    [pscustomobject]$completeOutput | ConvertTo-Json -Compress -Depth 5
    exit 0
}

# The server atomically pauses an already-running read-only discovery loop before
# it opens this owner window.  It still rejects any active external-write mode.
$loginPayload = Invoke-RestMethod `
    -UseBasicParsing `
    -Method Post `
    -Uri "$workspaceOrigin/api/platforms/boss_jobs/login-session" `
    -WebSession $privateSession.WebSession `
    -Headers @{
        "X-CSRF-Token" = $privateSession.CsrfToken
        "Origin" = $workspaceOrigin
    } `
    -ContentType "application/json" `
    -Body "{}" `
    -TimeoutSec 10
$result = $loginPayload.result

if ($result.externalWritePerformed -eq $true) {
    throw "owner_login_entry_reported_external_write"
}

$output = [ordered]@{
    contractVersion = "boss_owner_login_codex_entry_v2"
    status = [string]$result.status
    platformId = [string]$result.platformId
    retryAfterSeconds = $result.retryAfterSeconds
    reason = [string]$result.reason
    profilePath = $profilePath
    networkAccessPerformed = ($result.status -eq "started")
    externalWritePerformed = $false
}
[pscustomobject]$output | ConvertTo-Json -Compress -Depth 5

if ($result.status -in @("started", "already_running")) {
    exit 0
}
exit 2
