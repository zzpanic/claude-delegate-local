<#
.SYNOPSIS
    Install the delegate-local (and optionally local-deep-research) skills into Claude Code.

.DESCRIPTION
    Copies skills/<name> into ~/.claude/skills/<name> and creates ~/.claude-delegate/config.json
    from config/config.example.json if it does not exist yet. Never overwrites an existing config.
    An existing skill folder is left alone unless -Force is given, in which case it is renamed to
    <name>.bak-<timestamp> first (nothing is deleted).

.EXAMPLE
    pwsh ./install.ps1                                # both skills
    pwsh ./install.ps1 -Skills delegate-local         # just the core skill
    pwsh ./install.ps1 -Force                         # upgrade, backing up the old copies
#>
[CmdletBinding()]
param(
    [ValidateSet('delegate-local', 'local-deep-research')]
    [string[]]$Skills = @('delegate-local', 'local-deep-research'),
    [string]$SkillsDir = (Join-Path $HOME '.claude/skills'),
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSCommandPath

if ($Skills -contains 'local-deep-research' -and $Skills -notcontains 'delegate-local' -and
    -not (Test-Path (Join-Path $SkillsDir 'delegate-local'))) {
    throw 'local-deep-research runs on top of delegate-local. Install delegate-local too.'
}

# --- prerequisites (warn, do not block) ------------------------------------------------------
if ($PSVersionTable.PSVersion.Major -lt 7) {
    Write-Warning "Invoke-LocalDelegate.ps1 needs PowerShell 7+ (pwsh). This is $($PSVersionTable.PSVersion)."
}
foreach ($tool in @('claude', 'git')) {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { Write-Warning "'$tool' not found on PATH." }
}
if ($Skills -contains 'local-deep-research' -and -not (Get-Command python -ErrorAction SilentlyContinue)) {
    Write-Warning "'python' not found on PATH; local-deep-research's scripts need Python 3."
}

# --- skills ----------------------------------------------------------------------------------
$null = New-Item -ItemType Directory -Path $SkillsDir -Force
foreach ($name in $Skills) {
    $src = Join-Path $RepoRoot "skills/$name"
    $dst = Join-Path $SkillsDir $name
    if (Test-Path $dst) {
        if (-not $Force) {
            Write-Warning "$dst already exists; skipped. Re-run with -Force to back it up and replace it."
            continue
        }
        $bak = "$dst.bak-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
        Move-Item -LiteralPath $dst -Destination $bak
        Write-Host "Backed up existing $name to $bak"
    }
    Copy-Item -LiteralPath $src -Destination $dst -Recurse
    Get-ChildItem -LiteralPath $dst -Recurse -Directory -Filter '__pycache__' | Remove-Item -Recurse -Force
    Write-Host "Installed $name -> $dst"
}

# --- config (outside ~/.claude on purpose: Claude Code denies writes under it) ----------------
$delegateRoot = Join-Path $HOME '.claude-delegate'
$configPath   = Join-Path $delegateRoot 'config.json'
$null = New-Item -ItemType Directory -Path (Join-Path $delegateRoot 'jobs') -Force
$null = New-Item -ItemType Directory -Path (Join-Path $delegateRoot 'grades') -Force
if (Test-Path $configPath) {
    Write-Host "Kept existing $configPath"
} else {
    Copy-Item -LiteralPath (Join-Path $RepoRoot 'config/config.example.json') -Destination $configPath
    Write-Host "Created $configPath -- edit baseUrl, tiers and models for your server."
}

Write-Host @"

Next:
  1. Edit $configPath (baseUrl, tiers, models, maxConcurrent; braveSearchUrl for local-deep-research).
  2. Check model ranking:  pwsh "$SkillsDir/delegate-local/scripts/Get-LocalModel.ps1" -Tier default
  3. Smoke test:           see README.md -> "Verify the install".
"@
