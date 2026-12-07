---
name: delegate-local
description: Delegate bulk or mechanical work to a local model (any tool-use-capable model served over a native Anthropic /v1/messages endpoint, configured in ~/.claude-delegate/config.json; e.g. Qwen4-35B-A3B on llama-swap) running in its own isolated Claude Code harness, passing instructions and results as files on disk. Use when a task is large but low-judgement -- summarizing or triaging long logs and documents, first-pass extraction across many files, bulk mechanical rewrites, drafting boilerplate, or cross-checking a large file against a spec -- and you want to avoid spending cloud tokens reading all of it. Also use when the user says "delegate this", "send this to the local model", "run this on qwen", or "do this locally".
user-invocable: false
---

# Delegate to the local model

Runs a second, isolated Claude Code process against the local model resolved from
`~/.claude-delegate/config.json` (`baseUrl` + `tiers`). The endpoint must speak the native
Anthropic `/v1/messages` API (verified with llama-swap and LM Studio). The reference
setup is `qwen4-35b-a3b` on llama-swap: 262144-token context, default effort `high`. The local
worker gets Read, Glob, Grep, Write and Edit: a real agent loop, not a one-shot completion. You
hand it a brief on disk and read its answer from disk.

**Up to `maxConcurrent` jobs run at once** (match it to the server's parallel slots; 3 on the
reference setup). Independent jobs should be launched together with `--async`; any extra job
waits `QUEUED` for a free slot.

## Standing directive: fix the rule, not just the job

**This skill is self-improving — fix the architecture, not just the instance.** When the user
flags a bad result, a misread brief, a wrong default, a grading call they disagree with, or any
case these instructions did not anticipate, the job is not done when that one output is fixed. It
is done when **this skill is updated so the same class of problem is handled by default next
time**: `SKILL.md`, `assets/TASK.template.md`, `assets/SYSTEM.md`, `references/protocol.md`,
`references/grading.md`, a script, or `~/.claude-delegate/config.json`, whichever one let it
happen. Treat every correction as a bug report against the skill:

1. Fix the instance (re-run, steer, or repair the output).
2. Fix the rule that allowed it, in the same session. If a rule is wrong or missing, change it
   here; never work around it silently.
3. Record it: a `source: "judge"` corpus row for the job (see `references/grading.md`), and a
   dated line in `references/protocol.md` if it is a new gotcha.
4. If the skill directory is under version control, commit the instance fix and the rule fix
   together.

This is a standing directive, not an optional nicety.

## When this pays off, and when it does not

**Delegate:** long logs and documents to summarize or triage, first-pass extraction across many
files, bulk mechanical rewrites, boilerplate drafting, checking a large file against a spec.

**Do not delegate:** anything needing web access (the worker has none), multi-repo reasoning, work
requiring judgement you will act on without reading, or anything latency-sensitive. A local turn
takes tens of seconds to minutes.

**The economics.** A local job costs no cloud tokens but real wall-clock time. It wins when the input
is bulky and the output is small. It loses when you end up reading everything back anyway — which is
what the two write scopes below exist to prevent.

## Workflow

1. **Write the brief.** Copy `assets/TASK.template.md` and fill it in. The `## Output contract`
   section is the important one: state exactly what `RESULT.md` must contain, specifically enough
   that compliance is a yes/no question. List inputs as **absolute paths** — never paste file
   contents into the brief, the worker reads them in place. Also fill in:
   - **`Rung:`** the task's shape, L0 retrieve to L5 judge+act. Check `corpus.py ladder` first: route to a
     model/effort whose cell is `EST` at that rung, and treat `-` (unprobed) as unknown, not as fine.
     If no cell has cleared the rung, split the job or drop a rung.
   - **`## Deliverables`** numbered D1, D2, ... Every ask goes here, not in prose. The worker
     answers with a `## Coverage` block, and the grader counts silent omissions.
   - Before sending, **read the brief back as the worker will**: contradictions and asks hidden in
     prose are invisible from the writing side.

2. **Run it.** The scripts are standard-library Python and run the same in bash, zsh or
   PowerShell, on Windows, Linux or macOS (use `python3` where `python` is not Python 3):

   ```
   python "$HOME/.claude/skills/delegate-local/scripts/delegate.py" run --name triage --task-file <brief.md> --read-path <dir-or-file>
   ```

   It prints one JSON object: `Status`, `JobDir`, `ResultPath`, ... Exit code 0 = `DONE` (or
   launched, with `--async`), 1 = `FAILED`/`TIMEOUT`, 2 = refused before running (bad path, dirty
   tree, effort the model does not accept).

3. **Read `out/RESULT.md`** from the returned job directory. Nothing else needs reading unless
   something went wrong. **Before opening it**, if you will act on the result, write down the one
   load-bearing claim you will re-verify yourself whatever it says. For L4/L5 jobs, consider a
   critique pass instead of reading it all: [references/critique.md](references/critique.md).

4. **Grade the job.** `python -I "$HOME/.claude/skills/delegate-local/scripts/grade_job.py" <JobDir> --append`
   records the mechanical controls (result written, contract headings, deliverable coverage,
   timeout, permission denials, Project-mode diff scope, cited `path:line` exists, repeated tool
   errors), tagged with the brief's rung, in
   `~/.claude-delegate/grades/observations.jsonl`. If you judged the result yourself (a wrong
   claim, a skipped item), add `source: "judge"` rows with `corpus.py add`. `corpus.py grades`
   turns the corpus plus benchmark scores into the per-model grade table that orders the tiers;
   `corpus.py ladder` shows which rungs each model/effort has passed (3 passes = `EST`, 2 fails =
   `CLOSED`).
   Rubric, control ids and what earlier grading taught about writing briefs:
   [references/grading.md](references/grading.md).

## Choosing the write scope

This is the decision that determines whether delegation actually saves anything.

| If the answer is… | Use | You read |
| :-- | :-- | :-- |
| something you need to **read** (a summary, a findings table, an assessment) | `Job` *(default)* | `out/RESULT.md` |
| a **change to files** you only need to **verify** | `--write-scope project --write-path <dirs>` | `diff.stat` + the manifest |

In `Project` mode the worker edits the real files and `RESULT.md` becomes a short manifest — one
line per file changed. Review the diff, not the files. Reading every changed file back defeats the
purpose.

```
python "$HOME/.claude/skills/delegate-local/scripts/delegate.py" run --name docstrings --task-file <brief.md> --write-scope project --write-path <repo>/src --project-root <repo>
```

`Project` mode **requires a clean git tree** and refuses otherwise (`STATUS=DIRTY_TREE`). That is
deliberate: it makes `git diff` exactly the worker's output and `git checkout .` a complete undo.

## Options that matter

| Flag | Default | Notes |
| :-- | :-- | :-- |
| `--tier default\|fast\|long` | `default` | Resolved against the live roster; see `~/.claude-delegate/config.json` |
| `--model <id>` | — | Overrides the tier. Rejected if the model lacks `tool_use` |
| `--read-path <paths>` | — | Added as working directories, write-denied. Files contribute their parent directory. Repeatable. Not a read wall: see `references/protocol.md` |
| `--write-path <paths>` | — | Project mode only: the only places the worker may write. Repeatable |
| `--effort low\|high\|xhigh` | model's default (`high` for qwen4) | Sent as `--effort`, validated per model from `models` in config.json. Qwen4 has **no `medium`**; the qwen3.8 fallback has no `high` |
| `--reasoning on\|off` | `on` | Thinking **cannot be disabled** through the CLI on these models: `off` falls back to effort `low` with a warning |
| `--timeout-sec <n>` | 900 | Wall clock, counted from when the job gets a slot. There is no turn cap — this is the only runaway guard |
| `--async` | off | Returns immediately; poll `STATUS`. The way to use the parallel slots |
| `--no-lock` | off | Skips the slot lock. Only if you accept more jobs than the server's 3 slots contending on the server |

## Multi-step work: plan here, execute there

A local 35B-A3B (3B active) will not hold a five-step refactor together. Split the thinking from the doing — plan with the
cloud model, hand each step down as its own job:

1. **Plan mode here.** Work out the steps, the order, and what "done" means for each. This is the
   part the local model is bad at, so do not delegate it.
2. **One `TASK.md` per step.** Each must stand alone: a worker starts cold with no memory of the
   previous step and no access to this conversation. State its inputs and its done-condition in full.
3. **Chain them with `--carry-from`**, which grants read access to the previous job's `out/` and tells
   the worker where the previous step's `RESULT.md` is.

   ```
   python "$HOME/.claude/skills/delegate-local/scripts/delegate.py" run --name step1-inventory --task-file step1.md --read-path <repo>/src
   # then, with the JobDir step 1 printed:
   python "$HOME/.claude/skills/delegate-local/scripts/delegate.py" run --name step2-rewrite --task-file step2.md --carry-from <step-1 JobDir> --write-scope project --write-path <repo>/src
   ```

4. **Check `STATUS` between steps.** `--carry-from` warns when the previous job did not finish `DONE`,
   but it will still run — chaining off a failed step propagates the failure silently otherwise.

Keep steps small and independently verifiable. If a step needs a paragraph of caveats to be
understood, it is two steps.

## When the worker gets stuck

`~/.claude-delegate/failures.log` gets one line per problem — failures, timeouts, dirty-tree
refusals, and `NUDGED` for jobs that forgot the deliverable and had to be asked again:

```
2026-08-01 18:31:20  NUDGED     20260801-183136-docstrings4   turns=12 denials=0 forgot RESULT.md, recovered
```

Tail it. Repeated `NUDGED` or `FAILED` on similar jobs means the brief is wrong, not the model.

To fix a brief without paying for a cold restart, **steer the existing session** — it reuses the
warm prefix cache and appends the correction to the job's `TASK.md` so the record stays honest:

```
python "$HOME/.claude/skills/delegate-local/scripts/delegate.py" steer "$HOME/.claude-delegate/jobs/20260801-183136-docstrings4" --prompt "You edited the wrong file. Only src/calc.py is in scope. Redo and rewrite RESULT.md."
```

## Writing briefs the local model can actually follow

A small local quant is literal and loops when stuck. What works:

- **Say how many things there are.** "There are four incidents. Cover all four." It will otherwise
  stop early and read as complete.
- **Name the sections you want**, in order. It matches headings well and prose instructions poorly.
- **Never ask it to decide something open-ended.** It is non-interactive and cannot ask you; give it
  a default and tell it to record the assumption.
- **One job, one goal.** Split multi-part work into separate jobs rather than one long brief.

## When a job comes back wrong

Check `STATUS` first, then:

| STATUS | Meaning |
| :-- | :-- |
| `QUEUED` | Waiting for one of the GPU slots (all in use). Not an error |
| `DONE` | Exit 0 and `RESULT.md` exists. Contract compliance is still on you to check |
| `FAILED` | Non-zero exit, or no `RESULT.md` — usually the worker looped. See `stream.jsonl` |
| `TIMEOUT` | Hit `--timeout-sec`. Child was killed |
| `DIRTY_TREE` | `Project` mode refused: uncommitted changes in the repo |

`references/protocol.md` has the job directory layout and the known gotchas.
