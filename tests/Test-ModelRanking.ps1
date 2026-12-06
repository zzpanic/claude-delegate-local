<#
.SYNOPSIS
    Tests delegate-local's model ranking (Get-LocalModel.ps1) against a mock /v1/models server.

.DESCRIPTION
    Starts an HttpListener on localhost that serves a llama-swap-style roster (and 404s LM Studio's
    /api/v0/models, so the basic-roster path is exercised), writes a throwaway config, and checks
    the tier-resolution rules described in docs/ranking-and-grading.md. Also parses every .ps1 in
    the repo. No network access and no real model needed.

    pwsh -NoProfile -File tests/Test-ModelRanking.ps1
#>
$ErrorActionPreference = 'Stop'
$Repo     = Split-Path -Parent (Split-Path -Parent $PSCommandPath)
$Resolver = Join-Path $Repo 'skills/delegate-local/scripts/Get-LocalModel.ps1'
$script:Failures = 0

function Assert-Equal($Name, $Expected, $Actual) {
    if ($Expected -eq $Actual) { Write-Host "PASS  $Name" -ForegroundColor Green }
    else { Write-Host "FAIL  $Name  expected=<$Expected> actual=<$Actual>" -ForegroundColor Red; $script:Failures++ }
}
function Assert-Throws($Name, [scriptblock]$Block, $Pattern) {
    try { & $Block; Write-Host "FAIL  $Name  (no error)" -ForegroundColor Red; $script:Failures++ }
    catch {
        if ($_.Exception.Message -match $Pattern) { Write-Host "PASS  $Name" -ForegroundColor Green }
        else { Write-Host "FAIL  $Name  wrong error: $($_.Exception.Message)" -ForegroundColor Red; $script:Failures++ }
    }
}

# --- 1. every script parses -------------------------------------------------------------------
Get-ChildItem -Path $Repo -Recurse -Filter *.ps1 | ForEach-Object {
    $errs = $null
    $null = [System.Management.Automation.Language.Parser]::ParseFile($_.FullName, [ref]$null, [ref]$errs)
    Assert-Equal "parses: $($_.Name)" 0 @($errs).Count
}

# --- 2. mock roster server ----------------------------------------------------------------------
$roster = @{ data = @(
    # Listed first and not loaded: must lose the tie-break to the loaded qwen4 below.
    @{ id = 'qwen3.8-27b-vllm'; context_length = 131072; capabilities = @{ function_calling = $true };  status = @{ value = 'unloaded' } }
    @{ id = 'qwen4-35b-a3b';    context_length = 262144; capabilities = @{ function_calling = $true };  status = @{ value = 'loaded' } }
    @{ id = 'nuextract3';       context_length = 32768;  capabilities = @{ function_calling = $false }; status = @{ value = 'loaded' } }
    @{ id = 'mystery-model' }   # no capability info: kept on a basic roster
) } | ConvertTo-Json -Depth 6

$port = Get-Random -Minimum 20000 -Maximum 40000
$listener = [System.Net.HttpListener]::new()
$listener.Prefixes.Add("http://localhost:$port/")
$listener.Start()
$server = Start-ThreadJob -ArgumentList $listener, $roster -ScriptBlock {
    param($l, $body)
    while ($l.IsListening) {
        try { $ctx = $l.GetContext() } catch { break }
        if ($ctx.Request.Url.AbsolutePath -eq '/v1/models') {
            $bytes = [Text.Encoding]::UTF8.GetBytes($body)
            $ctx.Response.ContentType = 'application/json'
            $ctx.Response.OutputStream.Write($bytes, 0, $bytes.Length)
        } else { $ctx.Response.StatusCode = 404 }
        $ctx.Response.Close()
    }
}

$cfgPath = Join-Path ([IO.Path]::GetTempPath()) "delegate-test-$port.json"
@{
    baseUrl = "http://localhost:$port"
    tiers   = @{
        default  = @('qwen4-35b-a3b', 'qwen3.8-27b')
        fallback = @('not-on-roster', 'qwen3.8')
        broad    = @('qwen')
        mystery  = @('mystery')
        nothing  = @('nope')
    }
} | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $cfgPath -Encoding utf8

function Resolve-Tier([string]$Tier) { & $Resolver -Tier $Tier -ConfigPath $cfgPath }

try {
    $r = Resolve-Tier default
    Assert-Equal 'first preference wins'                  'qwen4-35b-a3b'     $r.Id
    Assert-Equal 'context length comes from the roster'   262144              $r.ContextLength
    Assert-Equal 'basic roster path used'                 '/v1/models'        $r.RosterSource

    Assert-Equal 'falls through to the next preference'   'qwen3.8-27b-vllm'  (Resolve-Tier fallback).Id
    Assert-Equal 'loaded model wins a tie in one pref'    'qwen4-35b-a3b'     (Resolve-Tier broad).Id
    Assert-Equal 'no capability info is kept'             'mystery-model'     (Resolve-Tier mystery).Id

    Assert-Throws 'model without tool use is refused' { & $Resolver -Model 'nuextract3' -ConfigPath $cfgPath } 'cannot be used'
    Assert-Throws 'unknown model is refused'           { & $Resolver -Model 'ghost' -ConfigPath $cfgPath }      'is not on'
    Assert-Throws 'tier matching nothing throws'       { Resolve-Tier nothing }                                  'matched nothing'
    Assert-Throws 'undefined tier throws'              { Resolve-Tier undefined }                                'is not defined'
    Assert-Equal  'explicit -Model skips tiers' 'explicit' (& $Resolver -Model 'qwen3.8-27b-vllm' -ConfigPath $cfgPath).Tier
} finally {
    $listener.Stop(); $listener.Close()
    $server | Wait-Job -Timeout 5 | Out-Null; $server | Remove-Job -Force
    Remove-Item -LiteralPath $cfgPath -ErrorAction SilentlyContinue
}

if ($script:Failures) { Write-Host "`n$($script:Failures) failure(s)." -ForegroundColor Red; exit 1 }
Write-Host "`nAll ranking tests passed." -ForegroundColor Green
