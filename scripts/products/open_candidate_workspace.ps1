[CmdletBinding()]
param(
    [switch]$HealthCheckOnly,
    [switch]$NoBrowser
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$repositoryRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$env:DESKTOP_REPLY_AGENT_DATA_ROOT = "D:\ChatGPT\candidate_system_data\desktop_reply_agent"
$env:AI_CAREER_AGENT_DATA_ROOT = "D:\ChatGPT\candidate_system_data\ai_career_agent"
$workspaceUrl = "http://127.0.0.1:4328/"
$pythonwPath = Join-Path $repositoryRoot "work\.venv\Scripts\pythonw.exe"
$startingPagePath = Join-Path $PSScriptRoot "candidate_workspace_starting.html"

function Test-CandidateWorkspace {
    $client = $null
    try {
        # A raw loopback HTTP probe avoids the noticeable first-call startup cost of
        # Invoke-WebRequest in Windows PowerShell while still verifying our server.
        $client = New-Object System.Net.Sockets.TcpClient
        $connection = $client.ConnectAsync("127.0.0.1", 4328)
        if (-not $connection.Wait(350)) { return $false }

        $stream = $client.GetStream()
        $stream.ReadTimeout = 350
        $stream.WriteTimeout = 350
        $request = [Text.Encoding]::ASCII.GetBytes(
            "GET / HTTP/1.0`r`nHost: 127.0.0.1:4328`r`nConnection: close`r`n`r`n"
        )
        $stream.Write($request, 0, $request.Length)
        $reader = New-Object System.IO.StreamReader($stream, [Text.Encoding]::ASCII)
        $statusLine = $reader.ReadLine()
        $serverHeader = ""
        while (($line = $reader.ReadLine()) -ne $null -and $line -ne "") {
            if ($line -match "^Server:\s*(.+)$") { $serverHeader = $Matches[1] }
        }
        return (
            $statusLine -match "^HTTP/1\.[01] 200 " -and
            $serverHeader -eq "CandidateWorkspace/1.0"
        )
    } catch {
        return $false
    } finally {
        if ($null -ne $client) { $client.Dispose() }
    }
}

function Show-LauncherMessage([string]$Message) {
    $shell = New-Object -ComObject WScript.Shell
    [void]$shell.Popup($Message, 12, "职途同行", 16)
}

if ($HealthCheckOnly) {
    if (Test-CandidateWorkspace) { Write-Output "candidate_workspace_ready"; exit 0 }
    Write-Error "candidate_workspace_unavailable"; exit 1
}

try {
    $workspaceReady = Test-CandidateWorkspace
    if (-not $workspaceReady) {
        if (-not (Test-Path -LiteralPath $pythonwPath -PathType Leaf)) { throw "The local AI Career Workspace runtime was not found." }
        Start-Process -FilePath $pythonwPath -ArgumentList @("-m", "desktop_reply_agent.candidate_web_cli") -WorkingDirectory $repositoryRoot -WindowStyle Hidden

        # Give immediate visual feedback instead of leaving the hidden launcher
        # apparently idle during the Python service's cold start.
        $startingPageOpened = $false
        if (-not $NoBrowser -and (Test-Path -LiteralPath $startingPagePath -PathType Leaf)) {
            Start-Process -FilePath $startingPagePath
            $startingPageOpened = $true
        }

        $deadline = (Get-Date).AddSeconds(20)
        while ((Get-Date) -lt $deadline) {
            Start-Sleep -Milliseconds 150
            if (Test-CandidateWorkspace) {
                $workspaceReady = $true
                break
            }
        }
    } else {
        $startingPageOpened = $false
    }
    if (-not $workspaceReady) { throw "AI Career Workspace did not start within 20 seconds. Port 4328 may be in use." }
    if (-not $NoBrowser -and -not $startingPageOpened) { Start-Process $workspaceUrl }
} catch { Show-LauncherMessage $_.Exception.Message; exit 1 }
