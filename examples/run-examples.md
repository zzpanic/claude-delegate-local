# Invoking delegate-local: copy-paste reference

Each command prints one JSON object (`Status`, `JobDir`, `ResultPath`, ...). The commands work as
written in bash, zsh and PowerShell. Use `python3` if that is your Python 3. Replace the `<...>`
placeholders.

Set a shorthand first:

```sh
# bash / zsh
D="$HOME/.claude/skills/delegate-local/scripts/delegate.py"
```

```powershell
# PowerShell
$D = "$HOME/.claude/skills/delegate-local/scripts/delegate.py"
```

## 1. Job scope (default): the answer is something to read

```
python "$D" run --name triage --task-file examples/briefs/log-triage.md --read-path <logs-dir>
```

Then read `<JobDir>/out/RESULT.md`.

## 2. Project scope: the answer is a change to verify

The repo needs a clean git tree.

```
python "$D" run --name docstrings --task-file examples/briefs/docstrings-project-mode.md --write-scope project --write-path <repo>/src/calc --project-root <repo>
```

Then read `<JobDir>/diff.stat` and the manifest in `out/RESULT.md`.

## 3. Parallel: launch independent jobs together, then poll `STATUS`

```
python "$D" run --name part-a --task-file brief-a.md --async
python "$D" run --name part-b --task-file brief-b.md --async
python "$D" run --name part-c --task-file brief-c.md --async
```

Each command returns at once with `Status: QUEUED` and its `StatusFile`. A job is finished when
its `STATUS` file holds something other than `PREPARING`, `QUEUED` or `RUNNING`. If a job stays
queued for a long time with no `stream.jsonl`, read `<JobDir>/runner.log`.

## 4. Chain a multi-step plan

```
python "$D" run --name step1-inventory --task-file step1.md --read-path <repo>/src
python "$D" run --name step2-rewrite --task-file step2.md --carry-from <step-1 JobDir> --write-scope project --write-path <repo>/src
```

Check that step 1 finished `DONE` before you start step 2.

## 5. Steer a job that went wrong

Pass the full job path. Steering reuses the warm session.

```
python "$D" steer <JobDir> --prompt "You edited the wrong file. Only src/calc/add.py is in scope. Redo and rewrite RESULT.md."
```

## 6. Resume a job that never started

For example, an `--async` job that stayed `QUEUED` or `RUNNING` with no `stream.jsonl`:

```
python "$D" resume <JobDir>
```

## 7. See which jobs needed intervention

Read the end of `~/.claude-delegate/failures.log`:

- bash: `tail -n 20 ~/.claude-delegate/failures.log`
- PowerShell: `Get-Content ~/.claude-delegate/failures.log -Tail 20`
