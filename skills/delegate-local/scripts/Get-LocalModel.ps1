<#
.SYNOPSIS
    Resolve a delegate tier to a live, tool-use-capable model id on the local inference server.

.DESCRIPTION
    Queries LM Studio's /api/v0/models (rich: state, capabilities, context lengths) and falls back to
    the generic /v1/models when that endpoint is absent (e.g. llama-swap).

    The tool_use capability filter is load-bearing: handing the Claude Code harness a model without
    tool support (nuextract3, embedding models) fails on the first tool call with an opaque error.

.EXAMPLE
    ./Get-LocalModel.ps1 -Tier default
    ./Get-LocalModel.ps1 -Tier fast -AsJson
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

function Get-DelegateConfig {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) {
        throw "Delegate config not found at $Path. Create it (see the delegate-local skill) or pass -BaseUrl explicitly."
    }
    Get-Content -LiteralPath $Path -Raw | ConvertFrom-Json
}

function Test-Endpoint {
    param([string]$Url)
    try {
        $null = Invoke-RestMethod -Uri "$Url/v1/models" -TimeoutSec 5 -ErrorAction Stop
        return $true
    } catch { return $false }
}

function Resolve-BaseUrl {
    param([string]$Explicit, $Config)
    foreach ($candidate in @($Explicit, $env:DELEGATE_BASE_URL, $Config.baseUrl)) {
        if ($candidate) { return $candidate.TrimEnd('/') }
    }
    foreach ($candidate in @($Config.fallbackBaseUrls)) {
        if ($candidate -and (Test-Endpoint $candidate)) { return $candidate.TrimEnd('/') }
    }
    throw "No reachable local inference endpoint. Tried: $($Config.fallbackBaseUrls -join ', ')"
}

function Get-Roster {
    param([string]$BaseUrl)

    # LM Studio's native endpoint carries state / capabilities / context lengths.
    try {
        $rich = Invoke-RestMethod -Uri "$BaseUrl/api/v0/models" -TimeoutSec 10 -ErrorAction Stop
        return $rich.data | ForEach-Object {
            [pscustomobject]@{
                Id            = $_.id
                Type          = $_.type
                State         = $_.state
                MaxContext    = $_.max_context_length
                LoadedContext = $_.loaded_context_length
                Capabilities  = @($_.capabilities)
                Rich          = $true
            }
        }
    } catch {
        Write-Verbose "No /api/v0/models at $BaseUrl ($($_.Exception.Message)); falling back to /v1/models."
    }

    # Generic Anthropic/OpenAI-compatible roster. llama-swap adds context_length,
    # capabilities.function_calling and status.value; read them when present so the harness gets the
    # real context window instead of assuming 200k.
    $basic = Invoke-RestMethod -Uri "$BaseUrl/v1/models" -TimeoutSec 10 -ErrorAction Stop
    return $basic.data | ForEach-Object {
        $caps = @()
        $hasCapInfo = $false
        if ($_.PSObject.Properties['capabilities'] -and $_.capabilities -and
            $_.capabilities.PSObject.Properties['function_calling']) {
            $hasCapInfo = $true
            if ($_.capabilities.function_calling) { $caps += 'tool_use' }
        }
        $ctx   = if ($_.PSObject.Properties['context_length']) { $_.context_length } else { $null }
        $state = if ($_.PSObject.Properties['status'] -and $_.status -and $_.status.PSObject.Properties['value']) { $_.status.value } else { 'unknown' }
        [pscustomobject]@{
            Id            = $_.id
            Type          = 'llm'
            State         = $state
            MaxContext    = $ctx
            LoadedContext = $ctx
            Capabilities  = $caps
            HasCapInfo    = $hasCapInfo
            Rich          = $false
        }
    }
}

$config  = Get-DelegateConfig -Path $ConfigPath
$baseUrl = Resolve-BaseUrl -Explicit $BaseUrl -Config $config
$roster  = @(Get-Roster -BaseUrl $baseUrl)

if (-not $roster) { throw "Endpoint $baseUrl returned an empty model roster." }

# Only models that can actually drive the harness. Skipped entirely on a basic roster, where the
# server gives us nothing to filter on.
$isRich    = $roster[0].Rich
$candidates = if ($isRich) {
    @($roster | Where-Object { $_.Type -in @('llm', 'vlm') -and $_.Capabilities -contains 'tool_use' })
} else {
    # Basic roster: drop only models that explicitly report no function calling.
    @($roster | Where-Object { -not $_.HasCapInfo -or $_.Capabilities -contains 'tool_use' })
}

if (-not $candidates) {
    throw "No tool_use-capable model on $baseUrl. Full roster: $($roster.Id -join ', ')"
}

$chosen = $null

if ($Model) {
    $chosen = $candidates | Where-Object { $_.Id -eq $Model } | Select-Object -First 1
    if (-not $chosen) {
        $onRoster = $roster | Where-Object { $_.Id -eq $Model } | Select-Object -First 1
        if ($onRoster) {
            throw "Model '$Model' exists on $baseUrl but cannot be used: type=$($onRoster.Type), capabilities=[$($onRoster.Capabilities -join ',')]. It needs tool_use to run inside the Claude Code harness. Usable: $($candidates.Id -join ', ')"
        }
        throw "Model '$Model' is not on $baseUrl. Usable: $($candidates.Id -join ', ')"
    }
} else {
    $prefs = $config.tiers.$Tier
    if (-not $prefs) { throw "Tier '$Tier' is not defined in $ConfigPath. Defined: $($config.tiers.PSObject.Properties.Name -join ', ')" }

    foreach ($pref in $prefs) {
        $matched = @($candidates | Where-Object { $_.Id -like "*$pref*" })
        if ($matched) {
            # A cold load costs minutes on a 35B, so an already-loaded match wins.
            $chosen = ($matched | Sort-Object @{ Expression = { $_.State -eq 'loaded' }; Descending = $true } | Select-Object -First 1)
            break
        }
    }

    if (-not $chosen) {
        throw "Tier '$Tier' matched nothing on $baseUrl. Preferences: $($prefs -join ', '). Usable models: $($candidates.Id -join ', '). Update $ConfigPath."
    }
}

$result = [pscustomobject]@{
    Id            = $chosen.Id
    BaseUrl       = $baseUrl
    Tier          = if ($Model) { 'explicit' } else { $Tier }
    State         = $chosen.State
    ContextLength = if ($chosen.LoadedContext) { $chosen.LoadedContext } else { $chosen.MaxContext }
    MaxContext    = $chosen.MaxContext
    RosterSource  = if ($isRich) { '/api/v0/models' } else { '/v1/models' }
}

if ($AsJson) { $result | ConvertTo-Json -Compress } else { $result }
