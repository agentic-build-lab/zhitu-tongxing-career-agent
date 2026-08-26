param(
    [string]$ExtensionId = "japcaioacdpmcmnaigfbgejdlgdhnece",
    [string]$HostExecutable = "",
    [string]$DataRoot = ""
)

$ErrorActionPreference = "Stop"
if ($ExtensionId -notmatch "^[a-p]{32}$") {
    throw "Chrome扩展ID必须是32位a-p小写字母"
}

$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..\..")).Path
if (-not $HostExecutable) {
    $HostExecutable = Join-Path $ProjectRoot "outputs\browser_companion_native_host\browser_companion_native_host.exe"
}
$HostExecutable = (Resolve-Path $HostExecutable).Path
if ([string]::IsNullOrWhiteSpace($DataRoot)) {
    $DataRoot = $env:AI_CAREER_AGENT_DATA_ROOT
}
if ([string]::IsNullOrWhiteSpace($DataRoot)) {
    $DataRoot = Join-Path $env:LOCALAPPDATA "ai_career_agent"
}
$InstallDirectory = Join-Path ([IO.Path]::GetFullPath($DataRoot)) "browser_companion"
$ManifestPath = Join-Path $InstallDirectory "com.ai_career_agent.browser_companion.json"
New-Item -ItemType Directory -Force -Path $InstallDirectory | Out-Null

$Manifest = @{
    name = "com.ai_career_agent.browser_companion"
    description = "AI Career Agent browser companion native bridge"
    path = $HostExecutable
    type = "stdio"
    allowed_origins = @("chrome-extension://$ExtensionId/")
}
$ManifestJson = $Manifest | ConvertTo-Json -Depth 4
[System.IO.File]::WriteAllText(
    $ManifestPath,
    $ManifestJson,
    [System.Text.UTF8Encoding]::new($false)
)

$RegistryPath = "HKCU:\Software\Google\Chrome\NativeMessagingHosts\com.ai_career_agent.browser_companion"
New-Item -Force -Path $RegistryPath | Out-Null
Set-Item -Path $RegistryPath -Value $ManifestPath
Write-Output "Native Messaging宿主已注册：$ManifestPath"
