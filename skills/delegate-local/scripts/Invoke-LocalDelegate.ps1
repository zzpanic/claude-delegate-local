<#
.SYNOPSIS
    Run a delegated job on the local model using a nested, isolated Claude Code harness.

.DESCRIPTION
    Scaffolds a job directory, generates per-job permissions, launches `claude -p` against the local
    inference server with a scrubbed environment, and captures the result.

    Two write scopes:
      Job     (default) the worker may only write inside <job>\out. RESULT.md is the deliverable.
      Project           the worker edits real files matching -WritePaths. RESULT.md is a manifest,
                        and a clean git tree is required so `git checkout .` is a complete undo.

.EXAMPLE
    .\Invoke-LocalDelegate.ps1 -Name triage -TaskFile .\TASK.md -ReadPaths C:\git\app\logs

.EXAMPLE
    .\Invoke-LocalDelegate.ps1 -Name docstrings -TaskFile .\TASK.md `
        -WriteScope Project -WritePaths C:\git\app\src -ProjectRoot C:\git\app
#>
[CmdletBinding(DefaultParameterSetName = 'New')]
param(
    [Parameter(ParameterSetName = 'New')][string]$Task,
    [Parameter(ParameterSetName = 'New')][string]$TaskFile,
    [Parameter(ParameterSetName = 'New')][string]$Name = 'job',
    [Parameter(ParameterSetName = 'New')][string]$Tier = 'default',
    [Parameter(ParameterSetName = 'New')][string]$Model,
    [Parameter(ParameterSetName = 'New')][string[]]$ReadPaths = @(),
    # Chain a multi-step plan: grants read access to a previous job's output and tells the worker
    # what it is, so step N can build on step N-1 without the orchestrator relaying the content.
    [Parameter(ParameterSetName = 'New')][string]$CarryFrom,
    # Opt-in: grants the worker a real web-search tool via a remote MCP server. Off by default so
    # every other existing call site (bulk rewrites, docstrings, triage -- none of which need or
    # want the extra context/capability) is unaffected.
    [Parameter(ParameterSetName = 'New')][switch]$BraveSearch,
    # Empty = 'braveSearchUrl' from config.json. Any MCP-over-HTTP server exposing Brave Search tools.
    [Parameter(ParameterSetName = 'New')][string]$BraveSearchUrl = '',
    [Parameter(ParameterSetName = 'New')][ValidateSet('Job', 'Project')][string]$WriteScope = 'Job',
    [Parameter(ParameterSetName = 'New')][string[]]$WritePaths = @(),
    [Parameter(ParameterSetName = 'New')][string]$ProjectRoot,
    [Parameter(ParameterSetName = 'New')][ValidateSet('on', 'off')][string]$Reasoning = 'on',
    # Effort level passed to the claude CLI as --effort, which reaches the server as
    # output_config.effort. Each model's chat template accepts its own set (qwen4: low/high/xhigh;
    # qwen3.8: low/medium/xhigh -- a level outside the set is a 400 on the first request), so the
    # allowed set and the default come from the 'models' profile in config.json and are validated
    # against the resolved model. Empty = the profile's defaultEffort. Persisted in run.json, so
    # Resume/Steer reuse the same effort.
    [Parameter(ParameterSetName = 'New')][ValidateSet('', 'low', 'medium', 'high', 'xhigh')][string]$Effort = '',
    [Parameter(ParameterSetName = 'New')][int]$TimeoutSec,
    [Parameter(ParameterSetName = 'New')][string]$BaseUrl,
    [Parameter(ParameterSetName = 'New')][switch]$Async,
    [Parameter(ParameterSetName = 'New')][switch]$NoLock,

    [Parameter(ParameterSetName = 'Resume', Mandatory)][string]$ResumeJob,

    # Steer a job that went wrong: reuse its session (and its warm prefix cache) with a new
    # instruction, instead of paying for a cold restart.
    [Parameter(ParameterSetName = 'Steer', Mandatory)][string]$SteerJob,
    [Parameter(ParameterSetName = 'Steer', Mandatory)][string]$Prompt
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

# Windows PowerShell 5.1's ProcessStartInfo predates ArgumentList (.NET 4.6.2+),
# so the process-launch helper below dies with a cryptic PropertyNotFoundException
# on the first child start (observed 2026-11-17: every async child silently
# never ran). Fail fast with an actionable message instead.
if ($PSVersionTable.PSVersion.Major -lt 7) {
    throw "Invoke-LocalDelegate.ps1 must run under pwsh 7 or newer; this process is Windows PowerShell $($PSVersionTable.PSVersion). Re-host it, e.g.: pwsh -NoProfile -File Invoke-LocalDelegate.ps1 <args>"
}

$ScriptDir    = Split-Path -Parent $PSCommandPath
$SkillRoot    = Split-Path -Parent $ScriptDir
# NOT under ~/.claude -- Claude Code treats that tree as a sensitive path and denies Write/Edit
# inside it, which silently breaks every job.
$DelegateRoot = Join-Path $HOME '.claude-delegate'
$ConfigPath   = Join-Path $DelegateRoot 'config.json'
$LockPath     = Join-Path $DelegateRoot '.gpu.lock'

# ----------------------------------------------------------------------------- helpers

function Set-Status {
    param([string]$JobDir, [string]$Value)
    Set-Content -LiteralPath (Join-Path $JobDir 'STATUS') -Value $Value -NoNewline -Encoding utf8
}

function Write-FailureLog {
    # One line per problem, appended to a single file. The point is to notice a model looping on the
    # same failure without having to open job directories -- tail this, then fix the brief and
    # -Resume the session.
    param([string]$JobDir, [string]$Status, [string]$Note = '')
    $name = Split-Path -Leaf $JobDir
    $line = '{0}  {1,-10} {2,-28} {3}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Status, $name, $Note
    Add-Content -LiteralPath (Join-Path $DelegateRoot 'failures.log') -Value $line.TrimEnd() -Encoding utf8
}

function ConvertTo-RulePath {
    # Claude Code permission patterns use forward slashes.
    param([string]$Path)
    ($Path -replace '\\', '/').TrimEnd('/')
}

function Test-IsUnder {
    param([string]$Child, [string]$Parent)
    $c = (ConvertTo-RulePath $Child).ToLowerInvariant()
    $p = (ConvertTo-RulePath $Parent).ToLowerInvariant()
    return ($c -eq $p) -or $c.StartsWith("$p/")
}

function Resolve-ExistingPath {
    param([string]$Path)
    $resolved = Resolve-Path -LiteralPath $Path -ErrorAction SilentlyContinue
    if (-not $resolved) { throw "Path does not exist: $Path" }
    return $resolved.Path
}

function Get-ContextDir {
    # --add-dir takes directories; a file input contributes its parent.
    param([string]$Path)
    if (Test-Path -LiteralPath $Path -PathType Container) { return $Path }
    return (Split-Path -Parent $Path)
}

function Invoke-Git {
    param([string]$Root, [string[]]$GitArgs)
    $out = & git -C $Root @GitArgs 2>&1
    if ($LASTEXITCODE -ne 0) { throw "git $($GitArgs -join ' ') failed in ${Root}: $out" }
    return $out
}

function Test-LockStale {
    # Age alone is a bad staleness test: a killed job holds its lock for the full TTL and blocks
    # everything behind it. The holder's liveness is the real signal.
    param([string]$Path, [int]$LockTimeoutSec)
    $content = Get-Content -LiteralPath $Path -Raw -ErrorAction SilentlyContinue
    if ($content -match 'pid=(\d+)') {
        $holder = [int]$Matches[1]
        if ($holder -eq $PID) { return $true }
        if (-not (Get-Process -Id $holder -ErrorAction SilentlyContinue)) {
            Write-Warning "GPU lock held by dead process $holder; reclaiming."
            return $true
        }
        return $false
    }
    # Unparseable lock file: fall back to age.
    $age = ((Get-Date) - (Get-Item -LiteralPath $Path).LastWriteTime).TotalSeconds
    if ($age -gt $LockTimeoutSec) { Write-Warning "Removing unparseable GPU lock (age ${age}s)."; return $true }
    return $false
}

function Get-MaxConcurrent {
    # Read live from config.json each time, so a slot-count change applies to the next job.
    try {
        $c = Get-Content -LiteralPath $ConfigPath -Raw | ConvertFrom-Json
        $p = $c.PSObject.Properties['maxConcurrent']
        if ($p -and [int]$p.Value -ge 1) { return [int]$p.Value }
    } catch { }
    return 1
}

$script:HeldLockPath = $null

function Enter-GpuLock {
    # A counting lock: slots .gpu.lock.1 .. .gpu.lock.N (N = maxConcurrent in config.json; the reference
    # server runs 3 parallel sessions since the 2026-12-05 qwen4 upgrade). Each slot is the old
    # single-file lock -- CreateNew is the atomic claim, liveness is the staleness test.
    param([int]$LockTimeoutSec, [int]$WaitSec = 600)
    $deadline = (Get-Date).AddSeconds($WaitSec)
    while ($true) {
        $slots = Get-MaxConcurrent
        for ($i = 1; $i -le $slots; $i++) {
            $slotPath = "$LockPath.$i"
            if ((Test-Path -LiteralPath $slotPath) -and (Test-LockStale -Path $slotPath -LockTimeoutSec $LockTimeoutSec)) {
                Remove-Item -LiteralPath $slotPath -Force -ErrorAction SilentlyContinue
            }
            try {
                $fs = [System.IO.File]::Open($slotPath, 'CreateNew', 'Write', 'None')
                $sw = [System.IO.StreamWriter]::new($fs)
                $sw.Write("pid=$PID started=$((Get-Date).ToString('o'))")
                $sw.Flush(); $sw.Dispose(); $fs.Dispose()
                $script:HeldLockPath = $slotPath
                return
            } catch [System.IO.IOException] {
                # Slot taken; try the next one.
            }
        }
        if ((Get-Date) -gt $deadline) {
            throw "Could not acquire one of $slots GPU lock slots ($LockPath.1..$slots) within ${WaitSec}s. All slots are busy. Use -NoLock to override."
        }
        Start-Sleep -Seconds 5
    }
}

function Exit-GpuLock {
    # Release only the slot this process holds -- never another job's.
    if ($script:HeldLockPath -and (Test-Path -LiteralPath $script:HeldLockPath)) {
        Remove-Item -LiteralPath $script:HeldLockPath -Force -ErrorAction SilentlyContinue
    }
    $script:HeldLockPath = $null
}

function Get-ModelProfile {
    # The 'models' entry in config.json whose key is a substring of the model id (first match).
    # Returns $null when there is none; callers then skip validation and fall back to defaults.
    param($Config, [string]$ModelId)
    $models = $Config.PSObject.Properties['models']
    if (-not $models -or -not $models.Value) { return $null }
    foreach ($p in $models.Value.PSObject.Properties) {
        if ($ModelId -like "*$($p.Name)*") { return $p.Value }
    }
    return $null
}

function Resolve-Effort {
    # Explicit > $env:DELEGATE_EFFORT > the model profile's defaultEffort > 'medium' (legacy).
    # Validated against the profile's 'efforts' list when there is one.
    param([string]$Requested, $ModelProfile, [string]$ModelId)
    $effort = if ($Requested) { $Requested }
              elseif ($env:DELEGATE_EFFORT) { $env:DELEGATE_EFFORT }
              elseif ($ModelProfile -and $ModelProfile.PSObject.Properties['defaultEffort']) { [string]$ModelProfile.defaultEffort }
              else { 'medium' }
    if ($ModelProfile -and $ModelProfile.PSObject.Properties['efforts']) {
        $allowed = @($ModelProfile.efforts)
        if ($effort -notin $allowed) {
            throw "Effort '$effort' is not accepted by $ModelId (its chat template takes $($allowed -join ' / ')). See 'models' in $ConfigPath."
        }
    }
    return $effort
}

# ----------------------------------------------------------------------------- prepare

function New-DelegateJob {
    $config = Get-Content -LiteralPath $ConfigPath -Raw | ConvertFrom-Json

    if (-not $Task -and -not $TaskFile) { throw 'Provide -Task <text> or -TaskFile <path>.' }
    $taskText = if ($TaskFile) { Get-Content -LiteralPath (Resolve-ExistingPath $TaskFile) -Raw } else { $Task }
    if (-not $taskText.Trim()) { throw 'The task brief is empty.' }

    $slug   = ($Name -replace '[^\w\-]', '-').Trim('-').ToLowerInvariant()
    if (-not $slug) { $slug = 'job' }
    $jobDir = Join-Path $DelegateRoot ('jobs/{0}-{1}' -f (Get-Date -Format 'yyyyMMdd-HHmmss'), $slug)
    $outDir = Join-Path $jobDir 'out'
    $null = New-Item -ItemType Directory -Path $outDir -Force

    Set-Content -LiteralPath (Join-Path $jobDir 'TASK.md') -Value $taskText -Encoding utf8
    Set-Status -JobDir $jobDir -Value 'PREPARING'

    # --- model ---------------------------------------------------------------
    $modelArgs = @{ Tier = $Tier; ConfigPath = $ConfigPath }
    if ($Model)   { $modelArgs.Model   = $Model }
    if ($BaseUrl) { $modelArgs.BaseUrl = $BaseUrl }
    $resolved = & (Join-Path $ScriptDir 'Get-LocalModel.ps1') @modelArgs
    # Resolve and validate the effort now, against the model actually chosen, so a bad level
    # fails before the job starts instead of as a 400 on the worker's first request.
    $resolvedEffort = Resolve-Effort -Requested $Effort -ModelProfile (Get-ModelProfile -Config $config -ModelId $resolved.Id) -ModelId $resolved.Id

    # --- web search (opt-in) --------------------------------------------------
    $braveUrl = $null
    if ($BraveSearch) {
        $braveUrl = $BraveSearchUrl
        if (-not $braveUrl) {
            $bp = $config.PSObject.Properties['braveSearchUrl']
            if ($bp -and $bp.Value) { $braveUrl = [string]$bp.Value }
        }
        if (-not $braveUrl) {
            throw "-BraveSearch needs an MCP server URL: pass -BraveSearchUrl or set 'braveSearchUrl' in $ConfigPath."
        }
    }

    # --- paths ---------------------------------------------------------------
    $carryDir = $null
    if ($CarryFrom) {
        $carryDir = Resolve-ExistingPath (Join-Path (Resolve-ExistingPath $CarryFrom) 'out')
        $prevStatus = (Get-Content -LiteralPath (Join-Path (Resolve-ExistingPath $CarryFrom) 'STATUS') -Raw -ErrorAction SilentlyContinue)
        if ($prevStatus -and $prevStatus.Trim() -ne 'DONE') {
            Write-Warning "Carrying from a job whose STATUS is $($prevStatus.Trim()) -- its output may be incomplete."
        }
        $ReadPaths = @($ReadPaths) + $carryDir
    }
    $readAbs  = @($ReadPaths  | Where-Object { $_ } | ForEach-Object { Resolve-ExistingPath $_ })
    $writeAbs = @($WritePaths | Where-Object { $_ } | ForEach-Object { Resolve-ExistingPath $_ })

    if ($WriteScope -eq 'Project') {
        if (-not $writeAbs) { throw '-WriteScope Project requires -WritePaths. There is deliberately no blanket repo-write mode.' }
    } elseif ($writeAbs) {
        throw '-WritePaths is only meaningful with -WriteScope Project.'
    }

    $contextDirs = @(($readAbs + $writeAbs) | ForEach-Object { Get-ContextDir $_ } | Sort-Object -Unique)

    # --- git preflight (Project mode) ---------------------------------------
    $gitRoot = $null; $gitHead = $null
    if ($WriteScope -eq 'Project') {
        $probe = if ($ProjectRoot) { Resolve-ExistingPath $ProjectRoot } else { Get-ContextDir $writeAbs[0] }
        try { $gitRoot = (Invoke-Git -Root $probe -GitArgs @('rev-parse', '--show-toplevel') | Out-String).Trim() }
        catch { Set-Status -JobDir $jobDir -Value 'FAILED'; throw "-WriteScope Project requires a git repo. $probe is not inside one, so there would be no way to review or undo the worker's edits." }

        $dirty = @(Invoke-Git -Root $gitRoot -GitArgs @('status', '--porcelain'))
        if ($dirty) {
            Set-Status -JobDir $jobDir -Value 'DIRTY_TREE'
            Write-FailureLog -JobDir $jobDir -Status 'DIRTY_TREE' -Note "$($dirty.Count) uncommitted entries in $gitRoot"
            throw "Working tree at $gitRoot is not clean ($($dirty.Count) entries). Project mode needs a clean tree so `git diff` is exactly the worker's output and `git checkout .` is a complete undo. Commit or stash first.`nJob dir: $jobDir"
        }
        $gitHead = (Invoke-Git -Root $gitRoot -GitArgs @('rev-parse', 'HEAD') | Out-String).Trim()
    }

    # --- per-job permissions -------------------------------------------------
    # An allow-list, not a deny-list. Under `acceptEdits` anything not explicitly denied is
    # auto-approved, including paths never passed to --add-dir -- a worker wrote its output to a
    # repo root that way. With defaultMode `default`, an unlisted path raises a permission prompt,
    # and a prompt in a non-interactive session is a denial. So writability must be enumerated.
    $writableDirs = @($outDir) + $writeAbs
    $allow = @()
    foreach ($w in $writableDirs) {
        $p = ConvertTo-RulePath $w
        $allow += @("Write($p)", "Write($p/**)", "Edit($p)", "Edit($p/**)")
    }

    # Deny is kept as a second layer over the read-only context dirs: it beats allow, so a stray
    # overlap between a read path and a write path still resolves read-only.
    $deny = @('NotebookEdit')

    # Ancestors of a write target are reachable (they are inside the detected workspace) and were
    # observed catching stray output -- a worker dropped RESULT.md in the repo root. Deny one level
    # deep with /* rather than /**, so the ancestor itself is sealed while the write target nested
    # below it stays writable.
    foreach ($w in $writeAbs) {
        $ancestor = Split-Path -Parent $w
        while ($ancestor -and $ancestor -ne (Split-Path -Parent $ancestor)) {
            $isTarget = $false
            foreach ($t in $writableDirs) { if (Test-IsUnder $ancestor $t) { $isTarget = $true; break } }
            if (-not $isTarget) {
                $a = ConvertTo-RulePath $ancestor
                $deny += @("Write($a/*)", "Edit($a/*)")
            }
            $ancestor = Split-Path -Parent $ancestor
        }
    }
    foreach ($dir in $contextDirs) {
        $writable = $false
        foreach ($w in $writeAbs) { if ((Test-IsUnder $dir $w) -or (Test-IsUnder $w $dir)) { $writable = $true; break } }
        if ($writable) { continue }
        $p = ConvertTo-RulePath $dir
        $deny += @("Write($p)", "Write($p/**)", "Edit($p)", "Edit($p/**)")
    }
    # Do NOT add a deny for a write target's PARENT directory. A bare Edit(<dir>) rule matches the
    # whole subtree, so denying the parent of -WritePaths also denies -WritePaths itself, and the
    # worker ends up unable to touch the very files it was sent to edit. The loop above is
    # sufficient: only paths actually handed to --add-dir are reachable, and each is denied unless
    # it is a write target.

    $settings = [ordered]@{
        permissions = [ordered]@{
            defaultMode = 'default'
            allow       = @($allow | Sort-Object -Unique)
            deny        = @($deny  | Sort-Object -Unique)
        }
        includeCoAuthoredBy = $false
    }
    $settingsPath = Join-Path $jobDir 'settings.json'
    $settings | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $settingsPath -Encoding utf8

    # --- system prompt -------------------------------------------------------
    $resultAbs = Join-Path $outDir 'RESULT.md'
    $scopeText = if ($WriteScope -eq 'Project') {
        "you are editing a real project in place. You may create and modify files only under: $($writeAbs -join '; '). Everything else you can see is READ-ONLY. Make the smallest edits that satisfy the brief. RESULT.md must be a MANIFEST, not a copy of your work: one line per file you changed, saying what you changed and why. Do not paste changed file contents into RESULT.md -- the reviewer reads the diff."
    } else {
        "you may only create and modify files inside your current working directory. Every other path you can see is READ-ONLY, including everything under the Inputs section. RESULT.md is the deliverable itself, so put the actual work in it."
    }
    if ($carryDir) {
        $scopeText += " The previous step's output is at $carryDir\RESULT.md -- read it first; it is the starting point for this step."
    }
    # Spell out the absolute destination. "your current working directory" is not reliable enough --
    # a worker resolved it against the git root it could see and dropped RESULT.md there instead.
    $systemText = (Get-Content -LiteralPath (Join-Path $SkillRoot 'assets/SYSTEM.md') -Raw).
        Replace('{{WRITE_SCOPE}}', $scopeText).
        Replace('{{RESULT_PATH}}', $resultAbs)

    # --- run manifest --------------------------------------------------------
    $run = [ordered]@{
        jobDir        = $jobDir
        name          = $slug
        createdAt     = (Get-Date).ToString('o')
        model         = $resolved.Id
        baseUrl       = $resolved.BaseUrl
        tier          = $resolved.Tier
        contextLength = $resolved.ContextLength
        modelState    = $resolved.State
        reasoning     = $Reasoning
        effort        = $resolvedEffort
        braveSearch    = [bool]$BraveSearch
        braveSearchUrl = $braveUrl
        writeScope    = $WriteScope
        readPaths     = $readAbs
        writePaths    = $writeAbs
        contextDirs   = $contextDirs
        gitRoot       = $gitRoot
        gitHead       = $gitHead
        timeoutSec    = if ($TimeoutSec) { $TimeoutSec } else { [int]$config.defaultTimeoutSec }
        lockTimeoutSec = [int]$config.lockTimeoutSec
        authToken     = [string]$config.authToken
        systemPrompt  = $systemText
        noLock        = [bool]$NoLock
    }
    $run | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $jobDir 'run.json') -Encoding utf8

    return $jobDir
}

# ----------------------------------------------------------------------------- execute

function Invoke-DelegateRun {
    param([string]$JobDir, [string]$SteerPrompt)

    $run     = Get-Content -LiteralPath (Join-Path $JobDir 'run.json') -Raw | ConvertFrom-Json
    $outDir  = Join-Path $JobDir 'out'
    $taskText = Get-Content -LiteralPath (Join-Path $JobDir 'TASK.md') -Raw

    $claude = (Get-Command claude -ErrorAction Stop).Source

    # NOTE: do NOT add --bare. It collapses the toolset to Edit+Read only -- no Write, Glob or Grep --
    # which strands the worker with no way to create RESULT.md. Its other benefits (no hooks, no
    # auto-memory, no CLAUDE.md discovery) are reproduced by the env vars below instead.
    #
    # Denying a bare tool name removes that tool from the model's context entirely, so this list is
    # both the security boundary and the main context-size lever for a small model.
    $blockedTools = @(
        'Bash', 'BashOutput', 'KillShell', 'WebFetch', 'WebSearch', 'Task', 'NotebookEdit',
        'TodoWrite', 'ExitPlanMode', 'Artifact', 'CronCreate', 'CronDelete', 'CronList',
        'DesignSync', 'EnterWorktree', 'ExitWorktree', 'Monitor', 'PushNotification',
        'ReportFindings', 'ScheduleWakeup', 'SendMessage', 'TaskCreate', 'TaskGet', 'TaskList',
        'TaskOutput', 'TaskStop', 'TaskUpdate', 'Workflow'
    )

    # MCP is opt-in per job (see -BraveSearch). Default stays '{"mcpServers":{}}' -- byte-identical
    # to before this existed -- so every non-web call site is untouched. When enabled, the
    # server-level permission pattern ('mcp__brave-search') covers whatever tools that server
    # exposes without needing to hardcode their exact names here.
    $mcpConfigJson = if ($run.braveSearch) {
        (@{ mcpServers = @{ 'brave-search' = @{ type = 'http'; url = [string]$run.braveSearchUrl } } } |
            ConvertTo-Json -Depth 5 -Compress)
    } else {
        '{"mcpServers":{}}'
    }
    $allowedTools = @('Read', 'Glob', 'Grep', 'Write', 'Edit')
    if ($run.braveSearch) { $allowedTools += 'mcp__brave-search' }

    $baseArgs = @(
        '--disable-slash-commands',
        '--strict-mcp-config',
        '--mcp-config', $mcpConfigJson,
        '--settings', (Join-Path $JobDir 'settings.json'),
        '--append-system-prompt', $run.systemPrompt,
        '--allowed-tools'
    ) + $allowedTools + @(
        '--disallowed-tools'
    ) + $blockedTools + @(
        '--permission-mode', 'default',
        '--exclude-dynamic-system-prompt-sections',
        '--output-format', 'stream-json', '--verbose'
    )
    foreach ($d in @($run.contextDirs)) { $baseArgs += @('--add-dir', [string]$d) }
    # Effort is sent explicitly, validated against the model's profile in config.json: omitting it
    # lets the CLI send its own default ('high'), which some templates reject (qwen3.8).
    # Property access is strict-mode-safe for run.json files written before -Effort existed;
    # those (and jobs recorded with an empty effort) re-resolve via Resolve-Effort, so
    # Resume/Steer on old jobs still reach the server.
    # Thinking off cannot be forced through this CLI against a non-Anthropic model id (probed
    # 2026-12-05 with a logging proxy: neither MAX_THINKING_TOKENS=0 nor alwaysThinkingEnabled=false
    # puts a 'thinking' field in the request, and the CLI sends output_config.effort even without
    # --effort, so the server's template default -- thinking on -- applies). For a model whose
    # profile sets 'reasoningOffEffort' (qwen4: 'low'), -Reasoning off therefore means "the
    # lightest thinking level", with a warning.
    $cfg          = Get-Content -LiteralPath $ConfigPath -Raw | ConvertFrom-Json
    $modelProfile = Get-ModelProfile -Config $cfg -ModelId ([string]$run.model)
    $effortProp   = $run.PSObject.Properties['effort']
    $effort = Resolve-Effort -Requested $(if ($effortProp -and $effortProp.Value) { [string]$effortProp.Value } else { '' }) `
                             -ModelProfile $modelProfile -ModelId ([string]$run.model)
    $offProp = if ($modelProfile) { $modelProfile.PSObject.Properties['reasoningOffEffort'] } else { $null }
    if ($run.reasoning -eq 'off' -and $offProp -and $offProp.Value) {
        Write-Warning "-Reasoning off cannot disable thinking on $($run.model) through the CLI; using effort '$($offProp.Value)' (its lightest level) instead."
        $effort = [string]$offProp.Value
    }
    $baseArgs += @('--effort', $effort)

    # Environment: strip anything inherited that could point the child at cloud auth or flip a
    # presence-checked flag, then set exactly what we want. These vars are read as set-or-not, so
    # they must be REMOVED rather than set to 0.
    $scrubExact = @('DISABLE_TELEMETRY', 'DISABLE_ERROR_REPORTING', 'DISABLE_AUTOUPDATER',
                    'DISABLE_PROMPT_CACHING', 'ENABLE_PROMPT_CACHING_1H', 'FORCE_PROMPT_CACHING_5M',
                    'MAX_THINKING_TOKENS')
    $env2 = @{
        ANTHROPIC_BASE_URL                       = $run.baseUrl
        ANTHROPIC_AUTH_TOKEN                     = $run.authToken
        ANTHROPIC_API_KEY                        = $run.authToken
        ANTHROPIC_MODEL                          = $run.model
        ANTHROPIC_SMALL_FAST_MODEL               = $run.model
        ANTHROPIC_DEFAULT_OPUS_MODEL             = $run.model
        ANTHROPIC_DEFAULT_SONNET_MODEL           = $run.model
        ANTHROPIC_DEFAULT_HAIKU_MODEL            = $run.model
        CLAUDE_CODE_ATTRIBUTION_HEADER           = '0'
        ENABLE_PROMPT_CACHING_1H                 = '1'
        CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC = '1'
        DISABLE_TELEMETRY                        = '1'
        DISABLE_ERROR_REPORTING                  = '1'
        DISABLE_AUTOUPDATER                      = '1'
        # Standing in for --bare, which we cannot use (it removes Write/Glob/Grep).
        CLAUDE_CODE_DISABLE_AUTO_MEMORY          = '1'
        CLAUDE_CODE_DISABLE_BUNDLED_SKILLS       = '1'
        CLAUDE_CODE_DISABLE_WORKFLOWS            = '1'
        CLAUDE_CODE_DISABLE_ARTIFACT             = '1'
        CLAUDE_CODE_DISABLE_AGENT_VIEW           = '1'
        CLAUDE_CODE_DISABLE_FILE_CHECKPOINTING   = '1'
    }
    # Without this the CLI assumes a 200k window and budgets compaction against the wrong size.
    # Both vars are set from the live roster value (llama-swap's /v1/models context_length, 262144
    # for qwen4-35b-a3b and qwen3.8-27b-vllm): MAX_CONTEXT_TOKENS is the ceiling, AUTO_COMPACT_WINDOW is the
    # capacity compaction budgets against -- leaving them disagreeing just moves the cliff.
    if ($run.contextLength) {
        $env2.CLAUDE_CODE_MAX_CONTEXT_TOKENS  = [string][int]$run.contextLength
        $env2.CLAUDE_CODE_AUTO_COMPACT_WINDOW = [string][int]$run.contextLength
    }
    # Thinking off: kept for models/CLI versions that honour a zero budget. As of 2026-12-05 it has
    # no effect on the request against the reference server (see the effort block above); qwen4 maps -Reasoning off
    # to reasoningOffEffort instead. (qwen4's template would also refuse thinking-disabled together
    # with an effort: "Conflicting thinking settings".)
    if ($run.reasoning -eq 'off') { $env2.MAX_THINKING_TOKENS = '0' }

    $invokeChild = {
        param([string[]]$LeadArgs, [int]$Seconds)

        $psi = [System.Diagnostics.ProcessStartInfo]::new()
        $psi.FileName              = $claude
        $psi.WorkingDirectory      = $outDir
        $psi.UseShellExecute       = $false
        $psi.RedirectStandardOutput = $true
        $psi.RedirectStandardError  = $true
        $psi.RedirectStandardInput  = $true

        foreach ($a in (@($LeadArgs) + $baseArgs)) { $psi.ArgumentList.Add([string]$a) }

        foreach ($key in @($psi.Environment.Keys)) {
            if ($key -like 'ANTHROPIC_*' -or $key -like 'CLAUDE_CODE_*' -or $key -eq 'CLAUDECODE' -or
                $key -in $scrubExact) {
                $null = $psi.Environment.Remove($key)
            }
        }
        foreach ($kv in $env2.GetEnumerator()) { $psi.Environment[$kv.Key] = [string]$kv.Value }

        $proc = [System.Diagnostics.Process]::Start($psi)
        $proc.StandardInput.Close()
        $so = $proc.StandardOutput.ReadToEndAsync()
        $se = $proc.StandardError.ReadToEndAsync()

        $to = -not $proc.WaitForExit($Seconds * 1000)
        if ($to) { try { $proc.Kill($true) } catch { }; $null = $proc.WaitForExit(10000) }

        [pscustomobject]@{
            StdOut   = $so.GetAwaiter().GetResult()
            StdErr   = $se.GetAwaiter().GetResult()
            TimedOut = $to
            Exit     = if ($to) { -1 } else { $proc.ExitCode }
        }
    }

    $resultPath = Join-Path $outDir 'RESULT.md'

    # A prompt that starts with '-' is parsed by the CLI as an option: a brief with YAML frontmatter
    # ('---') failed three jobs at once on 2026-12-05 ("error: unknown option '---..."). Drop a
    # leading frontmatter block (metadata for the vault, not for the worker) and, as a backstop,
    # prefix any prompt that still starts with '-'.
    $safePrompt = {
        param([string]$Text)
        $t = $Text -replace '\A﻿?---[ \t]*\r?\n[\s\S]*?\r?\n---[ \t]*(\r?\n|\z)', ''
        $t = $t.TrimStart()
        if ($t.StartsWith('-')) { $t = "Brief:`n$t" }
        $t
    }
    # Steering reuses the existing session; a fresh run starts from the brief.
    $lead = if ($SteerPrompt) {
        $prev = Get-Content -LiteralPath (Join-Path $JobDir 'session') -Raw -ErrorAction SilentlyContinue
        if (-not $prev) { throw "No recorded session for $JobDir; cannot steer. Run the job first." }
        @('--resume', $prev.Trim(), '-p', (& $safePrompt $SteerPrompt))
    } else {
        @('-p', (& $safePrompt $taskText))
    }

    # QUEUED while waiting for a GPU slot; RUNNING (and the stopwatch the nudge budget uses) only
    # once a slot is held, so queue time is neither reported as work nor charged to -TimeoutSec.
    if (-not $run.noLock) {
        Set-Status -JobDir $JobDir -Value 'QUEUED'
        # How long a queued job waits for a slot: lockWaitSec in config.json (read live), default
        # 600. Raised to 7200 on 2026-12-05 so a backlog deeper than the slot count does not fail
        # while ~10-minute jobs ahead of it finish.
        $waitSec = 600
        try {
            $wc = (Get-Content -LiteralPath $ConfigPath -Raw | ConvertFrom-Json).PSObject.Properties['lockWaitSec']
            if ($wc -and [int]$wc.Value -gt 0) { $waitSec = [int]$wc.Value }
        } catch { }
        try { Enter-GpuLock -LockTimeoutSec ([int]$run.lockTimeoutSec) -WaitSec $waitSec }
        catch { Set-Status -JobDir $JobDir -Value 'FAILED'; throw }
    }
    Set-Status -JobDir $JobDir -Value 'RUNNING'
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    try {
        $r1       = & $invokeChild $lead ([int]$run.timeoutSec)
        $stdout   = $r1.StdOut
        $stderr   = $r1.StdErr
        $timedOut = $r1.TimedOut
        $exit     = $r1.Exit

        # A small model will often do the work and then simply forget the deliverable. That is a
        # recoverable slip, not a failed job -- resume the same session and ask for it once. Cheap,
        # because the whole conversation is still in the server's prefix cache.
        if (-not $timedOut -and $exit -eq 0 -and -not (Test-Path -LiteralPath $resultPath)) {
            $line = $stdout -split "`n" | Where-Object { $_ -match '"type"\s*:\s*"result"' } | Select-Object -Last 1
            $sid  = if ($line) { ($line | ConvertFrom-Json).session_id } else { $null }
            if ($sid) {
                Write-Warning "Worker finished without writing RESULT.md; resuming session $sid to ask for it."
                $remaining = [Math]::Max(120, [int]$run.timeoutSec - [int]$sw.Elapsed.TotalSeconds)
                $nudge = 'You did not write RESULT.md. Write it now, in your current working directory, satisfying the "## Output contract" section of the brief exactly. Use the Write tool. Do not redo the work and do not explain -- just write the file.'
                $r2 = & $invokeChild @('--resume', $sid, '-p', $nudge) $remaining
                $stdout += "`n" + $r2.StdOut
                if ($r2.StdErr) { $stderr += "`n" + $r2.StdErr }
                Set-Content -LiteralPath (Join-Path $JobDir 'nudged') -Value $sid -NoNewline -Encoding utf8
                if ($r2.TimedOut) { $timedOut = $true; $exit = -1 } elseif ($r2.Exit -ne 0) { $exit = $r2.Exit }
            }
        }
    } finally {
        if (-not $run.noLock) { Exit-GpuLock }
    }
    $sw.Stop()

    Set-Content -LiteralPath (Join-Path $JobDir 'stream.jsonl') -Value $stdout -Encoding utf8
    if ($stderr) { Set-Content -LiteralPath (Join-Path $JobDir 'stderr.log') -Value $stderr -Encoding utf8 }

    # Final stream-json line carries cost / turns / is_error.
    $resultLine = $stdout -split "`n" | Where-Object { $_ -match '"type"\s*:\s*"result"' } | Select-Object -Last 1
    if ($resultLine) { Set-Content -LiteralPath (Join-Path $JobDir 'result.json') -Value $resultLine -Encoding utf8 }

    # Project mode: capture the diff as the cheap review surface.
    if ($run.writeScope -eq 'Project' -and $run.gitRoot) {
        # Out-String keeps these writable when git returns nothing -- an empty diff is a meaningful
        # result ("the worker changed nothing"), not a reason to leave the file missing.
        ((& git -C $run.gitRoot diff --stat)        | Out-String) | Set-Content -LiteralPath (Join-Path $JobDir 'diff.stat')   -Encoding utf8
        ((& git -C $run.gitRoot diff)               | Out-String) | Set-Content -LiteralPath (Join-Path $JobDir 'diff.patch')  -Encoding utf8
        ((& git -C $run.gitRoot status --porcelain) | Out-String) | Set-Content -LiteralPath (Join-Path $JobDir 'changed.txt') -Encoding utf8
    }

    $hasResult = Test-Path -LiteralPath $resultPath
    $sessionId = if ($resultLine) { ($resultLine | ConvertFrom-Json).session_id } else { $null }
    if ($sessionId) { Set-Content -LiteralPath (Join-Path $JobDir 'session') -Value $sessionId -NoNewline -Encoding utf8 }

    $status = if ($timedOut) { 'TIMEOUT' } elseif ($exit -ne 0 -or -not $hasResult) { 'FAILED' } else { 'DONE' }
    Set-Status -JobDir $JobDir -Value $status

    # Log anything that needed intervention, including a DONE that only got there via the nudge --
    # a job that repeatedly needs nudging is a brief that needs rewriting.
    $turns    = if ($resultLine) { ($resultLine | ConvertFrom-Json).num_turns } else { '?' }
    $denials  = if ($resultLine) { @(($resultLine | ConvertFrom-Json).permission_denials).Count } else { '?' }
    $wasNudged = Test-Path -LiteralPath (Join-Path $JobDir 'nudged')
    if ($status -ne 'DONE') {
        $why = if ($timedOut) { "hit $($run.timeoutSec)s timeout" }
               elseif (-not $hasResult) { 'no RESULT.md even after nudge' }
               else { "exit $exit" }
        Write-FailureLog -JobDir $JobDir -Status $status -Note "turns=$turns denials=$denials  $why  -- $JobDir"
    } elseif ($wasNudged) {
        Write-FailureLog -JobDir $JobDir -Status 'NUDGED' -Note "turns=$turns denials=$denials  forgot RESULT.md, recovered  -- $JobDir"
    }

    [pscustomobject]@{
        Status     = $status
        JobDir     = $JobDir
        Model      = $run.model
        WriteScope = $run.writeScope
        Seconds    = [math]::Round($sw.Elapsed.TotalSeconds, 1)
        ExitCode   = $exit
        ResultPath = if ($hasResult) { $resultPath } else { $null }
    }
}

# ----------------------------------------------------------------------------- main

if ($PSCmdlet.ParameterSetName -eq 'Resume') {
    Invoke-DelegateRun -JobDir (Resolve-ExistingPath $ResumeJob)
    return
}

if ($PSCmdlet.ParameterSetName -eq 'Steer') {
    $sj = Resolve-ExistingPath $SteerJob
    # Append the correction so the job dir stays a full record of what was actually asked.
    Add-Content -LiteralPath (Join-Path $sj 'TASK.md') -Value "`n---`n`n## Correction (steered $(Get-Date -Format 'yyyy-MM-dd HH:mm'))`n`n$Prompt" -Encoding utf8
    Invoke-DelegateRun -JobDir $sj -SteerPrompt $Prompt
    return
}

$jobDir = New-DelegateJob

if ($Async) {
    $pwsh = (Get-Process -Id $PID).Path
    Start-Process -FilePath $pwsh `
        -ArgumentList @('-NoProfile', '-NonInteractive', '-File', $PSCommandPath, '-ResumeJob', $jobDir) `
        -WindowStyle Hidden | Out-Null
    Set-Status -JobDir $jobDir -Value 'RUNNING'
    [pscustomobject]@{
        Status     = 'RUNNING'
        JobDir     = $jobDir
        StatusFile = Join-Path $jobDir 'STATUS'
        ResultPath = Join-Path $jobDir 'out/RESULT.md'
        Hint       = "Poll STATUS until it reads DONE / FAILED / TIMEOUT, then read RESULT.md."
    }
    return
}

Invoke-DelegateRun -JobDir $jobDir
