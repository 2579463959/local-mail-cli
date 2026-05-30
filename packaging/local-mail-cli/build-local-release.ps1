[CmdletBinding()]
param(
    [string]$OutputRoot = "local-dist"
)

$ErrorActionPreference = "Stop"

$PackageRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = (Resolve-Path -LiteralPath (Join-Path $PackageRoot "..\..")).Path
$OutputDir = Join-Path $RepoRoot $OutputRoot
$ReleaseRoot = Join-Path $OutputDir "local-mail-cli-release"
$ZipPath = Join-Path $OutputDir "local-mail-cli-release.zip"
$PackageSource = Join-Path $ReleaseRoot "local-mail-cli"
$RepoRootFull = [System.IO.Path]::GetFullPath($RepoRoot)
$ReleaseRootFull = [System.IO.Path]::GetFullPath($ReleaseRoot)
$ZipPathFull = [System.IO.Path]::GetFullPath($ZipPath)

if (-not $ReleaseRootFull.StartsWith($RepoRootFull + [System.IO.Path]::DirectorySeparatorChar)) {
    throw "Refusing to build release outside repo: $ReleaseRootFull"
}

if (-not $ZipPathFull.StartsWith($RepoRootFull + [System.IO.Path]::DirectorySeparatorChar)) {
    throw "Refusing to build zip outside repo: $ZipPathFull"
}

if (-not (Test-Path -LiteralPath (Join-Path $RepoRoot "pyproject.toml"))) {
    throw "Missing pyproject.toml at $RepoRoot"
}

New-Item -ItemType Directory -Force -Path $OutputDir | Out-Null

if (Test-Path -LiteralPath $ReleaseRoot) {
    Remove-Item -LiteralPath $ReleaseRoot -Recurse -Force
}

if (Test-Path -LiteralPath $ZipPath) {
    Remove-Item -LiteralPath $ZipPath -Force
}

New-Item -ItemType Directory -Force -Path $ReleaseRoot | Out-Null
New-Item -ItemType Directory -Force -Path $PackageSource | Out-Null

$PackageItems = @(
    "local_mail",
    "README.md",
    "AI_USAGE.md",
    "LOCAL_MAIL.md",
    "TEST.md",
    "CONTRIBUTING.md",
    "SECURITY.md",
    "LICENSE",
    "pyproject.toml",
    "setup.py"
)

foreach ($item in $PackageItems) {
    $source = Join-Path $RepoRoot $item
    if (Test-Path -LiteralPath $source) {
        Copy-Item -LiteralPath $source -Destination $PackageSource -Recurse
    }
}

Copy-Item -LiteralPath (Join-Path $RepoRoot "skills") -Destination (Join-Path $ReleaseRoot "skills") -Recurse
Copy-Item -LiteralPath (Join-Path $PackageRoot "install.ps1") -Destination (Join-Path $ReleaseRoot "install.ps1")
Copy-Item -LiteralPath (Join-Path $PackageRoot "install.bat") -Destination (Join-Path $ReleaseRoot "install.bat")
Copy-Item -LiteralPath (Join-Path $PackageRoot "README.md") -Destination (Join-Path $ReleaseRoot "README.md")

Get-ChildItem -LiteralPath $ReleaseRoot -Recurse -Directory |
    Where-Object { $_.Name -in @("__pycache__", ".pytest_cache") -or $_.Name.EndsWith(".egg-info") } |
    Remove-Item -Recurse -Force

Get-ChildItem -LiteralPath $ReleaseRoot -Recurse -File |
    Where-Object { $_.Extension -in @(".pyc", ".pyo", ".log") } |
    Remove-Item -Force

Compress-Archive -LiteralPath $ReleaseRoot -DestinationPath $ZipPath -Force

Write-Host "Built release folder: $ReleaseRoot"
Write-Host "Built zip: $ZipPath"
