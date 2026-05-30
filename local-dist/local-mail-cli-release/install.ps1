[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$PackageSource = Join-Path $Root "local-mail-cli"
$SkillSource = Join-Path $Root "skills\local-mail-cli"
$SkillsRoot = Join-Path $env:USERPROFILE ".codex\skills"
$SkillTarget = Join-Path $SkillsRoot "local-mail-cli"

function Resolve-Python {
    $python = Get-Command python -ErrorAction SilentlyContinue
    if ($python) {
        return @{ Command = $python.Source; UseLauncher = $false }
    }

    $py = Get-Command py -ErrorAction SilentlyContinue
    if ($py) {
        return @{ Command = $py.Source; UseLauncher = $true }
    }

    throw "Python was not found. Install Python 3.10+ and rerun this installer."
}

function Invoke-Python {
    param([string[]]$Arguments)

    if ($script:Python.UseLauncher) {
        & $script:Python.Command -3 @Arguments
    } else {
        & $script:Python.Command @Arguments
    }

    if ($LASTEXITCODE -ne 0) {
        throw "Python command failed: $($Arguments -join ' ')"
    }
}

if (-not (Test-Path -LiteralPath (Join-Path $PackageSource "pyproject.toml"))) {
    throw "Missing local-mail-cli package at $PackageSource"
}

if (-not (Test-Path -LiteralPath (Join-Path $SkillSource "SKILL.md"))) {
    throw "Missing skill source at $SkillSource"
}

$script:Python = Resolve-Python

Write-Host "Installing local-mail-cli..."
Invoke-Python @("-m", "pip", "install", "--upgrade", $PackageSource)

Write-Host "Installing Codex skill local-mail-cli..."
New-Item -ItemType Directory -Force -Path $SkillsRoot | Out-Null
$SkillsRootFull = (Resolve-Path -LiteralPath $SkillsRoot).Path
$SkillTargetFull = [System.IO.Path]::GetFullPath($SkillTarget)

if (-not $SkillTargetFull.StartsWith($SkillsRootFull + [System.IO.Path]::DirectorySeparatorChar)) {
    throw "Refusing to update skill outside Codex skills root: $SkillTargetFull"
}

if (Test-Path -LiteralPath $SkillTarget) {
    Remove-Item -LiteralPath $SkillTarget -Recurse -Force
}

Copy-Item -LiteralPath $SkillSource -Destination $SkillTarget -Recurse

Write-Host "Verifying CLI module..."
Invoke-Python @("-m", "local_mail", "--help")

Write-Host ""
Write-Host "Install complete."
Write-Host "Skill installed to: $SkillTarget"
Write-Host "Restart Codex or open a new Codex session so the skill list refreshes."
Write-Host "On first use, run: local-mail-cli account add --name work --default"
