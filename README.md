# Claude Delegate Local

Claude Code skills that let your cloud Claude session **hand bulk, low-judgement work to a local
model**. The local model runs inside its own isolated Claude Code harness, with real tools
(Read, Glob, Grep, Write, Edit). Briefs and results move as files on disk.

- **`delegate-local`**: the core skill. It ranks and picks a local model, runs a sandboxed
  `claude -p` worker against it, grades the outcome, and hands back a single file to read (or a
  git diff to review). Graded jobs accumulate into a per-model **grade table** (behaviour +
  tool-eval score + decode speed) that can reorder the model tiers.
- **`local-deep-research`**: a multi-topic web-research workflow built on delegate-local. Local workers
  search, **score** and file every source with YAML frontmatter. A deterministic validator gates
  the result, and the cloud model writes a cited report from the topic summaries only.

**Why:** reading a 40 MB log or rewriting 60 files costs a lot of cloud tokens and little judgement.
A local 30B-class model with a real agent loop does it for free, in wall-clock time. The cloud model
keeps the work it is good at: planning, judging, and checking a short result.

```
cloud Claude ──brief.md──▶ delegate.py ──▶ claude -p (local model, sandboxed)
     ▲                                                        │
     └──────────── STATUS + out/RESULT.md (or diff.stat) ◀────┘
```

## Contents

| Path | What |
| :-- | :-- |
| [`skills/delegate-local/`](skills/delegate-local/) | The skill: `SKILL.md`, scripts, brief template, worker system prompt, [protocol & gotchas](skills/delegate-local/references/protocol.md) |
| [`skills/local-deep-research/`](skills/local-deep-research/) | Research workflow: `SKILL.md`, scoring rubric, frontmatter schema, validator |
| [`docs/ranking-and-grading.md`](docs/ranking-and-grading.md) | **How model ranking, job grading, source scoring and the model grade table work** |
| [`skills/delegate-local/references/grading.md`](skills/delegate-local/references/grading.md) | Grading rubric: verdicts, severities, control catalog, corpus schema, grade-table formula, lessons for writing briefs |
| [`docs/self-improvement.md`](docs/self-improvement.md) | **How the skills improve themselves**: the correction loop (fix the rule, not just the job), the evidence loop (grades reorder the tiers), and the owner override |
| [`docs/architecture.md`](docs/architecture.md) | Isolation layers, job directory, concurrency, prompt caching |
| [`docs/configuration.md`](docs/configuration.md) | Every `config.json` key, and how to add your model |
| [`config/config.example.json`](config/config.example.json) | Config template |
| [`examples/`](examples/) | Example briefs, invocation cheat sheet, an example research tree |
| [`tests/`](tests/) | Runner, model-ranking, grading and validator tests (Python; a mock server and a fake `claude`, no model needed) |
| [`install.py`](install.py) | Installer |

## Requirements

- **Claude Code CLI** (`claude`) on PATH. The worker is a second `claude -p` process.
- **Python 3.9+**, standard library only, for everything: the runner, model ranking, grading and
  local-deep-research's scripts (PyYAML is used for one extra check if installed). Windows, Linux
  and macOS. Use `python3` wherever these docs say `python` if that is how your system names it.
- **git**, for Project write mode.
- **A local inference server that speaks the native Anthropic `/v1/messages` API**, serving a
  model with tool calling. Verified: llama-swap (basic `/v1/models` roster) and LM Studio (rich
  `/api/v0/models` roster). Reference setup: Qwen4-35B-A3B on llama-swap, 262k context,
  3 parallel slots.
- **Optional:** a Brave Search MCP server over HTTP, for local-deep-research (`--brave-search`).

## Install

```
git clone <this repo> claude-delegate-local
cd claude-delegate-local
python install.py                         # both skills; or: --skills delegate-local
```

This copies the skills to `~/.claude/skills/` and creates `~/.claude-delegate/config.json`. An
existing config is never overwritten. An existing skill folder is skipped unless you pass `--force`,
which renames it to a `.bak-<timestamp>` backup first.

Then edit `~/.claude-delegate/config.json`:

```jsonc
{
  "baseUrl": "http://<your-server>:<port>",
  "maxConcurrent": 3,                           // = your server's parallel slots
  "tiers":  { "default": ["<your-model-id>"] },  // ranked substring preferences
  "models": { "<your-model>": { "efforts": ["low","medium","high"], "defaultEffort": "medium" } },
  "braveSearchUrl": "http://<mcp-host>:<port>/mcp"   // local-deep-research only
}
```

Details are in [docs/configuration.md](docs/configuration.md). Never place the config or job root
under `~/.claude/`: Claude Code blocks writes there, and every job would fail.

### Verify the install

These work as written in bash, zsh and PowerShell:

```
# Model ranking resolves against your live server:
python "$HOME/.claude/skills/delegate-local/scripts/local_model.py" --tier default

# End-to-end smoke job: prints JSON with "Status": "DONE" and the ResultPath to read
python "$HOME/.claude/skills/delegate-local/scripts/delegate.py" run --name smoke --task "Write RESULT.md containing exactly the line: hello from the local model"
```

## Using it

Usually you don't call it yourself. The skill is `user-invocable: false`, so Claude reaches for it
on its own when a task is large and mechanical, or when you say "delegate this" or "run this
locally". Claude then:

1. writes a brief from [`assets/TASK.template.md`](skills/delegate-local/assets/TASK.template.md).
   Inputs are absolute paths, never pasted content, and the **Output contract** is precise enough
   that compliance is yes/no;
2. runs `delegate.py`, with several `--async` jobs in parallel for independent work;
3. reads `STATUS`, then **only** `out/RESULT.md`, or `diff.stat` in Project mode.

| The answer is… | Write scope | You read |
| :-- | :-- | :-- |
| something to **read** (summary, findings table) | `Job` (default) | `out/RESULT.md` |
| a **change to files** to verify | `--write-scope project --write-path <dirs>` (clean git tree required) | `diff.stat` + manifest |

The full flag reference is in [`SKILL.md`](skills/delegate-local/SKILL.md), and copy-paste
invocations are in [`examples/run-examples.md`](examples/run-examples.md).

## Ranking and grading, in brief

Full explanation, with diagrams and a worked example: **[docs/ranking-and-grading.md](docs/ranking-and-grading.md)**.

1. **Model ranking** (`local_model.py`). Only roster models with tool calling are candidates.
   A tier is an ordered list of id substrings: the first preference with any match wins, and
   within it an already-loaded model beats a cold one. The effort level is then validated against
   that model's profile *before* launch, so a bad level is not a 400 on the first request.
2. **Job grading** (`delegate.py`). `TIMEOUT` if the wall clock ran out, `FAILED` if
   the exit code was non-zero or there is no `RESULT.md`, otherwise `DONE`. A worker that exits
   cleanly but forgets its deliverable is **nudged** once in the same warm session. Every
   non-clean outcome (`FAILED`, `TIMEOUT`, `DIRTY_TREE`, `NUDGED`) gets a line in
   `~/.claude-delegate/failures.log` with turns and permission denials, so a bad brief shows up as
   a pattern.
3. **Source grading** (local-deep-research). The worker scores every page it reads:
   `relevance_score` (0–1, against *this topic*), `answers_topic` (full/partial/none) and
   `corroboration_score` (agreeing sources ÷ other sources). A page is filed only if relevance is
   ≥ 0.5 or it answers the topic. Search stops when coverage is reached, or at 4 rounds. Topic
   `status` and report `confidence` roll up from those scores, and `validate_frontmatter.py`
   enforces that all of it is present, well-typed and link-traceable before anything is called
   done.
4. **Model grading** (across jobs). `grade_job.py` turns each finished job into corpus rows: one
   per control (result written, contract headings, timeout, write-scope attempts, diff scope,
   cited `path:line` exists, repeated tool errors), each `kept` / `drift` / `breach` with a
   severity. You add judge rows for what a script cannot see. `corpus.py grades` combines the
   rows with tool-eval-bench scores and BetterBench decode speed into an A-F grade per model,
   ranks by grade then speed, and `--apply` writes the result into `tiers` (with a backup).

```
python -I "$HOME/.claude/skills/delegate-local/scripts/grade_job.py" <JobDir> --append
python -I "$HOME/.claude/skills/delegate-local/scripts/corpus.py" ingest-betterbench <results.json>
python -I "$HOME/.claude/skills/delegate-local/scripts/corpus.py" grades
python -I "$HOME/.claude/skills/delegate-local/scripts/corpus.py" ladder
```

## Tests

```
python -m unittest discover -s tests -v
```

Covers the runner end to end (a fake `claude` stands in for the worker: nudge, timeout and
process-tree kill, steer, Project mode and dirty-tree refusal, environment scrubbing), model
ranking against a mock `/v1/models` server, the slot lock, the job grader, the grade table and
ladder, and the research validator. No model or network access needed.

## Hard-won gotchas

Each of these cost real debugging time. Details are in
[protocol.md](skills/delegate-local/references/protocol.md).

- Job directories under `~/.claude/` are write-denied, so the worker can never deliver.
- `--bare` silently reduces the toolset to Edit + Read. Never use it.
- Some chat templates reject the CLI's default effort (`high`), so effort is always sent and
  validated per model.
- `--reasoning off` cannot actually disable thinking on non-Anthropic model ids through the CLI.
  It maps to the lightest effort level instead.
- A brief starting with `-` (e.g. YAML frontmatter `---`) is parsed as a CLI option. The script
  strips leading frontmatter.
- `total_cost_usd` in `result.json` is computed at cloud prices. Ignore it.
- There is no `--max-turns`. `--timeout-sec` is the only runaway guard.
- A bare tool name in `--allowed-tools` (`Edit`, `Write`) is an allow rule for every path, which
  overrides the per-job allow-list. The runner grants no file tool by name.
- Reads are not walled: Claude Code does not ask permission for read-only tools, so a worker can
  read any file your user can. Containment is for writes. Do not point it at a machine whose
  secrets a confused worker must not see.

## License

MIT. See [LICENSE](LICENSE).
