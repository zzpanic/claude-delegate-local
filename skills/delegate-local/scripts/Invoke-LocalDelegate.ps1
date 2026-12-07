<#
.SYNOPSIS
    DEPRECATED compatibility wrapper. The runner is now delegate.py (Python, any OS).

.DESCRIPTION
    Maps the old PowerShell parameters onto `python delegate.py` and returns the same object as
    before (Status, JobDir, ...). New code should call delegate.py directly:

      python ~/.claude/skills/delegate-local/scripts/delegate.py run --name triage --task-file TASK.md --read-path C:\logs

    This wrapper will be removed in a later release.
#>
[CmdletBinding(DefaultParameterSetName = 'New')]
param(
    [Parameter(ParameterSetName = 'New')][string]$Task,
    [Parameter(ParameterSetName = 'New')][string]$TaskFile,
    [Parameter(ParameterSetName = 'New')][string]$Name = 'job',
    [Parameter(ParameterSetName = 'New')][string]$Tier = 'default',
    [Parameter(ParameterSetName = 'New')][string]$Model,
    [Parameter(ParameterSetName = 'New')][string[]]$ReadPaths = @(),
    [Parameter(ParameterSetName = 'New')][string]$CarryFrom,
    [Parameter(ParameterSetName = 'New')][switch]$BraveSearch,
    [Parameter(ParameterSetName = 'New')][string]$BraveSearchUrl = '',
    [Parameter(ParameterSetName = 'New')][ValidateSet('Job', 'Project')][string]$WriteScope = 'Job',
    [Parameter(ParameterSetName = 'New')][string[]]$WritePaths = @(),
    [Parameter(ParameterSetName = 'New')][string]$ProjectRoot,
    [Parameter(ParameterSetName = 'New')][ValidateSet('on', 'off')][string]$Reasoning = 'on',
    [Parameter(ParameterSetName = 'New')][ValidateSet('', 'low', 'medium', 'high', 'xhigh')][string]$Effort = '',
    [Parameter(ParameterSetName = 'New')][int]$TimeoutSec,
    [Parameter(ParameterSetName = 'New')][string]$BaseUrl,
    [Parameter(ParameterSetName = 'New')][switch]$Async,
    [Parameter(ParameterSetName = 'New')][switch]$NoLock,
    [Parameter(ParameterSetName = 'Resume', Mandatory)][string]$ResumeJob,
    [Parameter(ParameterSetName = 'Steer', Mandatory)][string]$SteerJob,
    [Parameter(ParameterSetName = 'Steer', Mandatory)][string]$Prompt
)
$ErrorActionPreference = 'Stop'

$py = if ($IsWindows -or $PSVersionTable.PSVersion.Major -lt 6) { 'python' } else { 'python3' }
$script = Join-Path $PSScriptRoot 'delegate.py'

$pyArgs = switch ($PSCmdlet.ParameterSetName) {
    'Resume' { @('resume', $ResumeJob) }
    'Steer'  { @('steer', $SteerJob, '--prompt', $Prompt) }
    default {
        $a = @('run', '--name', $Name, '--tier', $Tier, '--write-scope', $WriteScope.ToLowerInvariant(),
               '--reasoning', $Reasoning)
        if ($Task)           { $a += @('--task', $Task) }
        if ($TaskFile)       { $a += @('--task-file', $TaskFile) }
        if ($Model)          { $a += @('--model', $Model) }
        foreach ($p in $ReadPaths  | Where-Object { $_ }) { $a += @('--read-path', $p) }
        foreach ($p in $WritePaths | Where-Object { $_ }) { $a += @('--write-path', $p) }
        if ($CarryFrom)      { $a += @('--carry-from', $CarryFrom) }
        if ($BraveSearch)    { $a += '--brave-search' }
        if ($BraveSearchUrl) { $a += @('--brave-search-url', $BraveSearchUrl) }
        if ($ProjectRoot)    { $a += @('--project-root', $ProjectRoot) }
        if ($Effort)         { $a += @('--effort', $Effort) }
        if ($TimeoutSec)     { $a += @('--timeout-sec', $TimeoutSec) }
        if ($BaseUrl)        { $a += @('--base-url', $BaseUrl) }
        if ($Async)          { $a += '--async' }
        if ($NoLock)         { $a += '--no-lock' }
        $a
    }
}

$out = & $py -I $script @pyArgs
if ($LASTEXITCODE -eq 2) { throw "delegate.py refused the job (see the error above)." }
($out | Out-String) | ConvertFrom-Json
