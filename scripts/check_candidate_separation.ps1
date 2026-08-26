[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$repositoryRoot = Split-Path -Parent $PSScriptRoot
$boundaryPath = Join-Path $repositoryRoot "config/product_boundaries.json"
$boundary = Get-Content -LiteralPath $boundaryPath -Raw | ConvertFrom-Json

if ($boundary.schemaVersion -ne "candidate_workspace_product_boundary_v2") {
    throw "Unexpected candidate boundary schema: $($boundary.schemaVersion)"
}

foreach ($relativePath in $boundary.forbiddenProductRoots) {
    $fullPath = Join-Path $repositoryRoot $relativePath
    if (Test-Path -LiteralPath $fullPath) {
        throw "Cross-product source remains in the candidate workspace: $relativePath"
    }
}

$sourceRoots = @($boundary.product.primaryCodeRoots) |
    ForEach-Object { Join-Path $repositoryRoot $_ } |
    Where-Object { Test-Path -LiteralPath $_ }
$sourceFiles = foreach ($sourceRoot in $sourceRoots) {
    Get-ChildItem -LiteralPath $sourceRoot -Recurse -File |
        Where-Object {
            $_.FullName -notmatch "[\\/](node_modules|dist|__pycache__)[\\/]" -and
            $_.Extension -in @(".py", ".js", ".mjs", ".ts", ".tsx")
        }
}

foreach ($forbiddenImport in $boundary.forbiddenProductImports) {
    $escapedImport = [regex]::Escape($forbiddenImport)
    $pattern = '(?m)^\s*(?:from\s+{0}(?:\.|\s)|import\s+{0}(?:\.|\s|$)|.*\b(?:require|import)\s*\(\s*[''"]{0})' -f $escapedImport
    foreach ($sourceFile in $sourceFiles) {
        if (Select-String -LiteralPath $sourceFile.FullName -Pattern $pattern -Quiet) {
            throw "Forbidden product import/reference '$forbiddenImport' found in $($sourceFile.FullName)"
        }
    }
}

$candidateRuntime = [IO.Path]::GetFullPath([string]$boundary.product.runtimeDataRoot).TrimEnd("\")
$recruiterRuntime = [IO.Path]::GetFullPath("D:\ChatGPT\招聘者助手运行数据").TrimEnd("\")
if ($candidateRuntime -eq $recruiterRuntime) {
    throw "Candidate and recruiter runtime roots must not be shared"
}

$legacyRecruiterDatabase = Join-Path $candidateRuntime "desktop_reply_agent/hr_recruitment.sqlite3"
if (Test-Path -LiteralPath $legacyRecruiterDatabase) {
    throw "Recruiter database remains in candidate runtime data: $legacyRecruiterDatabase"
}

Write-Host "Candidate workspace separation check passed"
