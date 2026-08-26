[CmdletBinding()]
param(
    [ValidateSet(
        "status",
        "doctor",
        "freeze-for-optimization",
        "metrics",
        "maintenance",
        "reset-health",
        "enable",
        "resume",
        "pause",
        "disable",
        "configure",
        "reconcile-browser-provenance",
        "research-plan",
        "research-next"
    )]
    [string]$Command = "status",
    [switch]$ExecuteResearch,
    [switch]$AllowGroundedProfessionalReplies,
    [switch]$DisableGroundedProfessionalReplies,
    [switch]$AllowHrReplies,
    [switch]$DisableHrReplies,
    [ValidateRange(0, 360)]
    [int]$ProjectBrowserInboxMinutes = 0,
    [ValidateRange(0, 1440)]
    [int]$DiscoveryMinutes = 0,
    [ValidateRange(0, 168)]
    [int]$DiscoveryCycleHours = 0,
    [ValidateRange(0, 1800)]
    [int]$ScheduleJitterSeconds = 0,
    [ValidateRange(0, 1440)]
    [int]$PlatformSecurityCooldownMinutes = 0,
    [ValidateRange(0, 1000)]
    [int]$MaximumEnqueuePerTick = 0,
    [ValidateSet("", "semi_automatic", "full_automatic")]
    [string]$ExecutionMode = "",
    [ValidateRange(1, 10)]
    [int]$MaximumResearchResults = 5
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$repositoryRoot = Split-Path -Parent $PSScriptRoot
$projectPython = Join-Path $repositoryRoot "work/.venv/Scripts/python.exe"

if (-not (Test-Path $projectPython)) {
    throw "Project environment is missing. Run bootstrap_project.ps1 first."
}

Push-Location $repositoryRoot
$commandExitCode = 0
try {
    $hasScheduleSettings = (
        $ProjectBrowserInboxMinutes -gt 0 -or
        $DiscoveryMinutes -gt 0 -or
        $DiscoveryCycleHours -gt 0 -or
        $ScheduleJitterSeconds -gt 0 -or
        $PlatformSecurityCooldownMinutes -gt 0 -or
        $MaximumEnqueuePerTick -gt 0 -or
        $ExecutionMode -ne ""
    )
    $arguments = @(
        "-m",
        "desktop_reply_agent.candidate_automation_cli",
        $Command
    )
    if ($hasScheduleSettings -and $Command -ne "configure") {
        throw "Schedule settings are only valid with configure."
    }
    if ($Command -eq "research-next") {
        $arguments += @("--maximum-results", "$MaximumResearchResults")
        if ($ExecuteResearch) {
            $arguments += "--execute"
        }
    }
    elseif ($Command -eq "configure") {
        if (
            $AllowGroundedProfessionalReplies -and
            $DisableGroundedProfessionalReplies
        ) {
            throw "Professional reply switches conflict."
        }
        if ($AllowHrReplies -and $DisableHrReplies) {
            throw "HR reply execution switches conflict."
        }
        if ($AllowGroundedProfessionalReplies) {
            $arguments += "--allow-grounded-professional-replies"
        }
        if ($DisableGroundedProfessionalReplies) {
            $arguments += "--disable-grounded-professional-replies"
        }
        if ($AllowHrReplies) {
            $arguments += "--allow-hr-replies"
        }
        if ($DisableHrReplies) {
            $arguments += "--disable-hr-replies"
        }
        if ($ProjectBrowserInboxMinutes -gt 0) {
            $arguments += @(
                "--project-browser-inbox-minutes",
                "$ProjectBrowserInboxMinutes"
            )
        }
        if ($DiscoveryMinutes -gt 0) {
            $arguments += @("--discovery-minutes", "$DiscoveryMinutes")
        }
        if ($DiscoveryCycleHours -gt 0) {
            $arguments += @(
                "--discovery-cycle-hours",
                "$DiscoveryCycleHours"
            )
        }
        if ($ScheduleJitterSeconds -gt 0) {
            $arguments += @(
                "--schedule-jitter-seconds",
                "$ScheduleJitterSeconds"
            )
        }
        if ($PlatformSecurityCooldownMinutes -gt 0) {
            $arguments += @(
                "--platform-security-cooldown-minutes",
                "$PlatformSecurityCooldownMinutes"
            )
        }
        if ($MaximumEnqueuePerTick -gt 0) {
            $arguments += @(
                "--maximum-enqueue-per-tick",
                "$MaximumEnqueuePerTick"
            )
        }
        if ($ExecutionMode -ne "") {
            $arguments += @("--execution-mode", $ExecutionMode)
        }
        if ($ExecuteResearch) {
            throw "ExecuteResearch is only valid with research-next."
        }
    }
    elseif ($ExecuteResearch) {
        throw "ExecuteResearch is only valid with research-next."
    }
    elseif (
        $AllowGroundedProfessionalReplies -or
        $DisableGroundedProfessionalReplies -or
        $AllowHrReplies -or
        $DisableHrReplies
    ) {
        throw "Professional reply switches are only valid with configure."
    }
    & $projectPython @arguments
    $commandExitCode = $LASTEXITCODE
}
finally {
    Pop-Location
}

if ($commandExitCode -ne 0) {
    [Console]::Error.WriteLine(
        "Candidate automation command failed: $Command (exit $commandExitCode)"
    )
    exit $commandExitCode
}
