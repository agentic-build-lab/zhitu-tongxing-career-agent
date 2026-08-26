[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("install", "remove", "status")]
    [string]$Action
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$repositoryRoot = Split-Path -Parent $PSScriptRoot
$projectPython = Join-Path $repositoryRoot "work/.venv/Scripts/python.exe"
$taskName = "ProjectCandidateAutomation"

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
    Write-Host "Candidate automation startup task removed: $taskName"
    exit 0
}

if (-not (Test-Path -LiteralPath $projectPython -PathType Leaf)) {
    throw "Project environment is missing. Run bootstrap_project.ps1 first."
}

$arguments = "-m desktop_reply_agent.candidate_automation_cli run"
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
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit (New-TimeSpan -Days 3)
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
    -Description "Candidate-side job discovery, inbox monitoring, and bounded application orchestration." `
    -Force | Out-Null

Write-Host "Candidate automation startup task installed: $taskName"
Write-Host "The task does not change runtime state or enable external actions."
