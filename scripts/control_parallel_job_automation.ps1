[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("start", "stop", "status")]
    [string]$Action,
    [string]$ConfigPath = "config/zhilian_auto_apply.json"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$repositoryRoot = Split-Path -Parent $PSScriptRoot
$projectPython = Join-Path $repositoryRoot "work/.venv/Scripts/python.exe"
$resolvedConfig = Join-Path $repositoryRoot $ConfigPath
$logDirectory = Join-Path $repositoryRoot "output/runtime_logs"
$confirmation = "I_AUTHORIZE_BOSS_AND_ZHILIAN_AUTOMATION"

if (-not (Test-Path -LiteralPath $projectPython -PathType Leaf)) {
    throw "Project environment is missing. Run bootstrap_project.ps1 first."
}
if (-not (Test-Path -LiteralPath $resolvedConfig -PathType Leaf)) {
    throw "Zhilian auto-apply config is missing: $resolvedConfig"
}

function Get-AutomationProcesses {
    $rows = Get-CimInstance Win32_Process -ErrorAction Stop | Where-Object {
        $_.Name -match '^python(w)?\.exe$' -and
        $_.CommandLine -like '*desktop_reply_agent.*_cli*' -and
        $_.CommandLine -match '\brun\b'
    }
    return @($rows | ForEach-Object {
        $platform = if (
            $_.CommandLine -like '*candidate_automation_cli*'
        ) {
            "boss"
        }
        elseif ($_.CommandLine -like '*zhilian_auto_apply_cli*') {
            "zhilian"
        }
        else {
            "other"
        }
        [pscustomobject]@{
            platform = $platform
            pid = [int]$_.ProcessId
            command_line = [string]$_.CommandLine
        }
    } | Where-Object { $_.platform -ne "other" })
}

function Invoke-ParallelController {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Command,
        [string[]]$ExtraArguments = @()
    )
    $arguments = @(
        "-m",
        "desktop_reply_agent.parallel_job_automation_cli",
        $Command
    ) + $ExtraArguments
    Push-Location $repositoryRoot
    try {
        & $projectPython @arguments
        $controllerExitCode = $LASTEXITCODE
    }
    finally {
        Pop-Location
    }
    if ($controllerExitCode -ne 0) {
        throw "Parallel automation controller failed: $Command (exit $controllerExitCode)"
    }
}

function Start-AutomationProcess {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Platform,
        [Parameter(Mandatory = $true)]
        [string]$ArgumentLine
    )
    New-Item -ItemType Directory -Path $logDirectory -Force | Out-Null
    $timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
    $stdoutPath = Join-Path $logDirectory ("{0}_{1}.out.log" -f $Platform, $timestamp)
    $stderrPath = Join-Path $logDirectory ("{0}_{1}.err.log" -f $Platform, $timestamp)
    $process = Start-Process `
        -FilePath $projectPython `
        -ArgumentList $ArgumentLine `
        -WorkingDirectory $repositoryRoot `
        -WindowStyle Hidden `
        -RedirectStandardOutput $stdoutPath `
        -RedirectStandardError $stderrPath `
        -PassThru
    return [pscustomobject]@{
        platform = $Platform
        pid = [int]$process.Id
        stdout = $stdoutPath
        stderr = $stderrPath
        process = $process
    }
}

if ($Action -eq "status") {
    Invoke-ParallelController -Command "status" -ExtraArguments @(
        "--config", $resolvedConfig
    )
    [pscustomobject]@{
        process_status = @(Get-AutomationProcesses)
        inspection_time = (Get-Date).ToString("o")
    } | ConvertTo-Json -Depth 5
    exit 0
}

if ($Action -eq "stop") {
    Invoke-ParallelController -Command "disarm"
    $remaining = Get-AutomationProcesses
    [pscustomobject]@{
        status = "graceful_stop_requested"
        processes_killed = $false
        still_exiting = $remaining
        note = "Both runners will stop at their next safe control check."
    } | ConvertTo-Json -Depth 5
    exit 0
}

$before = Get-AutomationProcesses
$bossWasRunning = @($before | Where-Object { $_.platform -eq "boss" }).Count -gt 0
$zhilianWasRunning = @($before | Where-Object { $_.platform -eq "zhilian" }).Count -gt 0

Invoke-ParallelController -Command "arm" -ExtraArguments @(
    "--config", $resolvedConfig,
    "--confirm", $confirmation
)

$started = @()
try {
    if (-not $bossWasRunning) {
        $started += Start-AutomationProcess `
            -Platform "boss" `
            -ArgumentLine "-m desktop_reply_agent.candidate_automation_cli run"
    }
    if (-not $zhilianWasRunning) {
        if ($resolvedConfig.Contains('"')) {
            throw "The Zhilian config path cannot contain a double quote."
        }
        $zhilianArguments = (
            '-m desktop_reply_agent.zhilian_auto_apply_cli run --config "{0}"' -f
            $resolvedConfig
        )
        $started += Start-AutomationProcess `
            -Platform "zhilian" `
            -ArgumentLine $zhilianArguments
    }
    Start-Sleep -Milliseconds 750
    $earlyExit = @($started | Where-Object { $_.process.HasExited })
    if ($earlyExit.Count -gt 0) {
        $details = @($earlyExit | ForEach-Object {
            [pscustomobject]@{
                platform = $_.platform
                exit_code = $_.process.ExitCode
                stderr = $_.stderr
            }
        }) | ConvertTo-Json -Compress
        throw "An automation process exited during startup: $details"
    }
}
catch {
    if ($bossWasRunning) {
        Push-Location $repositoryRoot
        try {
            & $projectPython -m desktop_reply_agent.zhilian_auto_apply_cli disarm
        }
        finally {
            Pop-Location
        }
    }
    else {
        Invoke-ParallelController -Command "disarm"
    }
    throw
}

[pscustomobject]@{
    status = "boss_and_zhilian_started"
    parallel = $true
    boss_already_running = $bossWasRunning
    zhilian_already_running = $zhilianWasRunning
    started = @($started | ForEach-Object {
        [pscustomobject]@{
            platform = $_.platform
            pid = $_.pid
            stdout = $_.stdout
            stderr = $_.stderr
        }
    })
    all_processes = @(Get-AutomationProcesses)
} | ConvertTo-Json -Depth 6
