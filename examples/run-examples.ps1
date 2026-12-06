# Copy-paste reference for invoking delegate-local. Not meant to be run top to bottom.
$D = "$HOME\.claude\skills\delegate-local\scripts\Invoke-LocalDelegate.ps1"

# 1. Job scope (default): the answer is something to READ -> out\RESULT.md
$job = & $D -Name triage -TaskFile .\examples\briefs\log-triage.md -ReadPaths C:\logs
Get-Content (Join-Path $job.JobDir 'out\RESULT.md')

# 2. Project scope: the answer is a CHANGE to verify -> diff.stat (needs a clean git tree)
$job = & $D -Name docstrings -TaskFile .\examples\briefs\docstrings-project-mode.md `
            -WriteScope Project -WritePaths C:\git\app\src\calc -ProjectRoot C:\git\app
Get-Content (Join-Path $job.JobDir 'diff.stat')

# 3. Parallel: launch independent jobs together, poll STATUS
$jobs = 'a', 'b', 'c' | ForEach-Object { & $D -Name "part-$_" -TaskFile ".\brief-$_.md" -Async }
while ($jobs | Where-Object { (Get-Content $_.StatusFile -Raw) -in 'PREPARING', 'QUEUED', 'RUNNING' }) { Start-Sleep 15 }
$jobs | ForEach-Object { '{0}  {1}' -f (Get-Content $_.StatusFile -Raw), $_.JobDir }

# 4. Chain a multi-step plan
$s1 = & $D -Name step1-inventory -TaskFile step1.md -ReadPaths C:\git\app\src
$s2 = & $D -Name step2-rewrite   -TaskFile step2.md -CarryFrom $s1.JobDir `
           -WriteScope Project -WritePaths C:\git\app\src

# 5. Steer a job that went wrong (pass the FULL job path; reuses the warm session)
& $D -SteerJob $job.JobDir -Prompt 'You edited the wrong file. Only src/calc/add.py is in scope. Redo and rewrite RESULT.md.'

# 6. See what needed intervention lately
Get-Content "$HOME\.claude-delegate\failures.log" -Tail 20
