<#
.SYNOPSIS
    DEPRECATED compatibility wrapper. Model resolution is now local_model.py (Python, any OS).

.DESCRIPTION
    Returns the same object as before (Id, BaseUrl, Tier, State, ContextLength, MaxContext,
    RosterSource). New code should call:

      python ~/.claude/skills/delegate-local/scripts/local_model.py --tier default

    This wrapper will be removed in a later release.
#>
[CmdletBinding()]
param(
    [string]$Tier = 'default',
    [string]$Model,
    [string]$BaseUrl,
    [string]$ConfigPath = (Join-Path $HOME '.claude-delegate/config.json'),
    [switch]$AsJson
)
$ErrorActionPreference = 'Stop'

$py = if ($IsWindows -or $PSVersionTable.PSVersion.Major -lt 6) { 'python' } else { 'python3' }
$a = @((Join-Path $PSScriptRoot 'local_model.py'), '--tier', $Tier, '--config', $ConfigPath)
if ($Model)   { $a += @('--model', $Model) }
if ($BaseUrl) { $a += @('--base-url', $BaseUrl) }

$out = & $py -I @a
if ($LASTEXITCODE -ne 0) { throw "local_model.py could not resolve a model (see the error above)." }
if ($AsJson) { $out } else { ($out | Out-String) | ConvertFrom-Json }
