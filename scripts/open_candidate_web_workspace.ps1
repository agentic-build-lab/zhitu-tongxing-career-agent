[CmdletBinding()]
param([switch]$HealthCheckOnly)

$entrypoint = Join-Path $PSScriptRoot "products\open_candidate_workspace.ps1"
& $entrypoint @PSBoundParameters
exit $LASTEXITCODE
