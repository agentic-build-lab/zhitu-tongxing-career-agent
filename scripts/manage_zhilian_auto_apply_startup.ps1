[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("install", "remove", "status", "start", "stop")]
    [string]$Action,
    [string]$ConfigPath = "config/zhilian_auto_apply.json"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$repositoryRoot = Split-Path -Parent $PSScriptRoot
$projectPython = Join-Path $repositoryRoot "work/.venv/Scripts/python.exe"
$resolvedConfig = Join-Path $repositoryRoot $ConfigPath
$taskName = "ProjectZhilianAutoApply"

if ($Action -eq "status") {
    $existing = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    if ($null -eq $existing) {
        [pscustomobject]@{
            task_name = $taskName
            installed = $false
            state = "not_installed"
        } | ConvertTo-Json
        exit 0
    }
    [pscustomobject]@{
        task_name = $taskName
        installed = $true
        state = [string]$existing.State
        executable = $existing.Actions.Execute
        arguments = $existing.Actions.Arguments
        working_directory = $existing.Actions.WorkingDirectory
    } | ConvertTo-Json
    exit 0
}

if ($Action -eq "remove") {
    $existing = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    if ($null -ne $existing) {
        Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
    }
    Write-Host "Zhilian auto-apply startup task removed: $taskName"
    exit 0
}

$existing = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if ($Action -eq "start") {
    if ($null -eq $existing) {
        throw "Zhilian auto-apply startup task is not installed."
    }
    Start-ScheduledTask -TaskName $taskName
    Write-Host "Zhilian auto-apply task started: $taskName"
    exit 0
}
if ($Action -eq "stop") {
    if ($null -ne $existing) {
        Stop-ScheduledTask -TaskName $taskName
    }
    Write-Host "Zhilian auto-apply task stopped: $taskName"
    exit 0
}

if (-not (Test-Path -LiteralPath $projectPython -PathType Leaf)) {
    throw "Project environment is missing. Run bootstrap_project.ps1 first."
}
if (-not (Test-Path -LiteralPath $resolvedConfig -PathType Leaf)) {
    throw "Zhilian auto-apply config is missing: $resolvedConfig"
}

$arguments = (
    '-m desktop_reply_agent.zhilian_auto_apply_cli run --config "{0}"' -f
    $resolvedConfig
)
$taskAction = New-ScheduledTaskAction `
    -Execute $projectPython `
    -Argument $arguments `
    -WorkingDirectory $repositoryRoot
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Hours 12)
$principal = New-ScheduledTaskPrincipal `
    -UserId $env:USERNAME `
    -LogonType Interactive `
    -RunLevel Limited

Register-ScheduledTask `
    -TaskName $taskName `
    -Action $taskAction `
    -Trigger $trigger `
    -Settings $settings `
    -Principal $principal `
    -Description "Zhilian application-only serial runner; never sends messages." `
    -Force | Out-Null

Write-Host "Zhilian auto-apply startup task installed: $taskName"
Write-Host "Installation does not enable the master switch or perform a platform write."
