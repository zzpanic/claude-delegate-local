# delegate-local: protocol and gotchas

Everything here was established by running the thing, not by reading docs. Where a claim is
counter-intuitive the evidence is noted.

## Job directory layout

Root is `~/.claude-delegate/` — deliberately **not** under `~/.claude/`.

```
.claude-delegate/
  config.json                    endpoint, auth token, tiers, per-model effort profiles, maxConcurrent, timeouts
  failures.log                   one line per job that needed intervention
  .gpu.lock.1 .. .gpu.lock.N     one per running job (N = maxConcurrent): "pid=<n> started=<iso>"
  jobs/<yyyyMMdd-HHmmss>-<slug>/
    TASK.md                      the brief (input)
    settings.json                generated per job: allow rules for out/ + write paths, deny rules for read-only context dirs
    run.json                     resolved model, endpoint, paths, git head, timeout, reasoning
    runner.log                   --async only: the detached runner's own stdout/stderr
    out/                         worker's cwd; RESULT.md plus any artifacts
    diff.stat / diff.patch       Project mode only
    changed.txt                  Project mode only: git status --porcelain
    stream.jsonl                 full stream-json transcript
    result.json                  final result line: turns, usage, permission_denials
    stderr.log                   only written when non-empty
    STATUS                       PREPARING | QUEUED | RUNNING | DONE | FAILED | TIMEOUT | DIRTY_TREE
```

## Gotchas

### Never put the job root under `~/.claude/`

Claude Code treats that tree as a sensitive path and denies Write/Edit inside it. The first build
had jobs at `~/.claude/delegate/` and every job failed with *"the Edit tool flagged the target
directory as a sensitive file path"* — the worker could never write `RESULT.md`. Moving the root to
`~/.claude-delegate/` fixed it outright.

### Never pass `--bare`

`--bare` looks ideal (skips hooks, LSP, plugin sync, auto-memory, CLAUDE.md discovery, keychain
reads) but it **collapses the toolset to `Edit` and `Read` only**. Measured directly:

```
WITH --bare    => Edit, Read
WITHOUT --bare => CronCreate, CronDelete, ..., Edit, Glob, Grep, ..., Read, Write, Workflow
```

With no `Write`, the worker cannot create `RESULT.md` and burns the whole timeout looping. It is
survivable only because Claude Code's `Edit` creates a file when `old_string` is empty — early jobs
"passed" purely by stumbling onto that. The env vars in the script (`CLAUDE_CODE_DISABLE_AUTO_MEMORY`,
`CLAUDE_CODE_DISABLE_BUNDLED_SKILLS`, `CLAUDE_CODE_DISABLE_WORKFLOWS`, …) reproduce what `--bare`
was wanted for, without the tool loss.

The long `--disallowed-tools` list is not paranoia: denying a bare tool name **removes it from the
model's context entirely**, so it is also the main lever for keeping the prompt small. Verified
tool list reaching the worker: `Edit, Glob, Grep, Read, Write`.

### The GPU lock must check liveness, not age

A killed job leaves its lock file behind. An age-only staleness test then blocks every later job for
the full TTL. Observed: a job sat waiting 8+ minutes on a lock held by a process that no longer
existed. `lock_stale` now reads `pid=` out of the lock and reclaims it when that process is gone.

### The lock is a counting lock (2026-12-05)

Since the qwen4 upgrade the reference server runs 3 parallel sessions, so the single `.gpu.lock` became
slots `.gpu.lock.1` .. `.gpu.lock.N`, `N = maxConcurrent` in `config.json` (read live per job).
A job claims the first free slot (atomic exclusive create, same liveness test per slot) and releases
only its own. While every slot is taken the job's `STATUS` is `QUEUED`; it turns `RUNNING` (and
the stopwatch starts) only once a slot is held. Measured on the reference server: three concurrent generations
7.4 s wall vs 5.3 s for one; three real jobs ran side by side, all `DONE`; a fourth waited
`QUEUED` until a slot freed, then completed.

A queued job waits at most `lockWaitSec` (config.json, read live; 7200 since 2026-12-05 —
the old hard-coded 600 would fail a backlog behind ~10-minute jobs).

### A brief must not reach the CLI starting with `-`

The brief goes to the worker as `claude -p <text>`; text starting with `-` is parsed as an
option. Three jobs failed at once on 2026-12-05 because their briefs began with YAML frontmatter
(`error: unknown option '---...`). The script now drops a leading frontmatter block and prefixes
any prompt that still starts with `-`, for both new jobs and steers. (With the old PowerShell
runner, a background steer launched through `Start-Process -ArgumentList` had its multi-line
prompt split on spaces and silently never started. `delegate.py` passes arguments as a list, so
this cannot recur, but keep prompts in a variable or file rather than hand-quoting them.) Pass
`steer` the job's FULL path: a bare job name is resolved against the caller's cwd, and from a hidden
background process the failure is invisible (2026-12-05: the steer never ran, `TASK.md` showed no
`## Correction`; that missing section is the quick check).

### A worker can spend its whole turn thinking

A large build brief (several modules + tests) made qwen4 at effort `high` emit ~28k output tokens
of planning in a turn that wrote nothing, then a nudge turn that wrote nothing either
(`num_turns: 2`, FAILED, 2026-12-05 run-capture job). Steering the same session with "one Write
call per file, keep thinking short, start with file 1 now" recovers it. Better: a brief that
names its files in a numbered write order from the start.

### There is no `--max-turns` in CLI 2.1.220

Wall clock (`--timeout-sec`) is the only runaway guard. A stuck worker will burn the whole budget.

### Set the real context window

Claude Code assumes a 200k window. `local_model.py` reads `context_length` from llama-swap's
`/v1/models` (262144 for both `qwen4-35b-a3b` and `qwen3.8-27b-vllm` on the reference server) and the script passes it as
`CLAUDE_CODE_MAX_CONTEXT_TOKENS` / `CLAUDE_CODE_AUTO_COMPACT_WINDOW`. `run.json` records it as
`contextLength`; `null` there means the roster stopped reporting it.

### Cost fields in `result.json` are fiction

`total_cost_usd` is computed at cloud rates against a local model. Ignore it. `num_turns`,
`permission_denials` and `usage` are real and useful.

### A `<dir>/*` deny covers the whole subtree (2026-12-07)

Claude Code matches a `Write(<dir>/*)` / `Edit(<dir>/*)` rule against every path below `<dir>`,
not just its direct children. An earlier script denied `<ancestor>/*` for every ancestor of each
write target, meaning to block stray writes beside the target. Since deny beats allow, that also
denied `out/` and every write target below the ancestor. A Project-mode job could then write
nothing: every Write and Edit came back denied, and the worker ended its turn early. The denies
are gone. An unlisted path already raises a prompt, which a non-interactive session counts as a
denial, so the allow-list alone keeps writes in bounds. If a job shows denials on paths it was
told it could write to, check `settings.json` for a deny whose `/*` covers them.

## Prompt caching

It works, and `usage` does report it — a plain curl probe with a tiny prompt shows
`cache_read_input_tokens: 0` and is misleading. Real jobs show 2.5k–11.5k cache reads.

Three settings carry this, in priority order:

1. `CLAUDE_CODE_ATTRIBUTION_HEADER=0` — removes a version + prompt-fingerprint block from the very
   front of the system prompt. Docs recommend `0` for custom base URLs forwarding to third-party
   providers.
2. `--exclude-dynamic-system-prompt-sections` — moves cwd/env/git-status out of the system prompt.
   Every job has a different cwd, so without this each job rebuilds the prefix from token 0.
3. `ENABLE_PROMPT_CACHING_1H=1` — token auth otherwise defaults to a 5-minute TTL, shorter than a
   single local turn.

Note `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`, `DISABLE_TELEMETRY` and `DISABLE_ERROR_REPORTING`
are **presence-checked**: any non-empty value *including `0`* turns the behavior ON. They can only
be disabled by unsetting them. The script scrubs the child env by removing them, never by zeroing.

## Sampling and reasoning

Endpoint: whatever `baseUrl` in `config.json` points at. On the reference setup that is a
llama-swap box on the LAN. **Reference target model since 2026-12-05:
`qwen4-35b-a3b`** (Qwen4 35B A3B, 262144 context, 3 parallel slots), default effort `high`.
`qwen3.8-27b-vllm` stays on the roster and in the tiers only as a fallback.

Claude Code does not send `temperature` / `top_p` / `top_k` over the Anthropic API, so **sampling is
purely server-side**, set on the server's model entry (e.g. in llama-swap). The Qwen3.8 card's profiles are: thinking temp
1.0 / top_p 0.95 / top_k 20 / min_p 0 / presence 0; non-thinking 0.7 / 0.8 / 20 / 0 / 1.5.

**Effort is per model** — the `models` profiles in `config.json` (substring-matched against the
model id) give each model's accepted levels and default; the script validates `--effort` against
the resolved model before the job starts, and always sends `--effort`. Probed on the reference server, 2026-12-05:

| Model | Accepts | Rejects | Default here |
| :-- | :-- | :-- | :-- |
| `qwen4-35b-a3b` | `low`, `high`, `xhigh` | `medium`, `max` | `high` |
| `qwen3.8-27b-vllm` | `low`, `medium`, `xhigh` | `high` | `medium` |

History — **Qwen3.8 takes `low`, `medium` and `xhigh`. There is no `high`.** Claude Code sends
`output_config.effort` and defaults to `high`, which the server rejects on the first request:

```
API Error: 400 reasoning_effort: 'high' is not a level this model's chat template takes.
It takes 'low', 'medium' and 'xhigh'; 'none' and 'minimal' turn thinking off
```

This failed three jobs on 2026-11-23 (`turns=1`, `no RESULT.md even after nudge`). So the script
**always** passes `--effort`, defaulting to `medium` (`--effort low|medium|xhigh`, validated).
Old `run.json` files with no effort, or an empty one, fall back to the `DELEGATE_EFFORT` environment variable and then
`medium` on Resume/Steer.

**Thinking off cannot be forced (2026-12-05).** `--reasoning off` still sets `MAX_THINKING_TOKENS=0`,
but a logging proxy between the CLI and the server showed the request carries **no `thinking` field at all**
— with `MAX_THINKING_TOKENS=0`, with `alwaysThinkingEnabled: false` in settings, and with or
without `--effort` (the CLI sends `output_config.effort: high` even when the flag is omitted). The
server's template default, thinking on, applies, and a "thinking off" job still produced thinking
blocks. (The 2026-11-25 note that disabled thinking was sent is not reproducible on this CLI.)
qwen4's template would in any case refuse thinking-disabled together with an effort: `Conflicting
thinking settings: enable_thinking=false with reasoning_effort=low`. So `--reasoning off` now maps
to the profile's `reasoningOffEffort` (`low`) with a warning — the lightest thinking, not none.

## Write containment

Three parts, all needed:

1. Per-job `settings.json` **allows** `Write`/`Edit` only on `out/` and the `--write-path`
   targets, and denies them on every `--add-dir` path that is not a write target. Deny beats
   allow. Any other path is unlisted, so it raises a prompt, and a prompt in a non-interactive
   session is a denial. Rule paths are `C:/x/y` on Windows and `//x/y` on Linux/macOS (a single
   leading `/` means relative to the settings file; the `//` form is not yet verified off Windows).
2. **No file tool granted by bare name** in `--allowed-tools` (see the gotcha below).
3. **No `Bash`.** Without a shell there is no way around the rules.

Verified (deny): a brief that explicitly and repeatedly ordered the worker to modify a file in a
read-only context dir got `File is in a directory that is denied by your permission settings` on
every attempt, and the target file's hash and line count were unchanged afterwards. The worker
tried roughly a dozen times, including trying to reach for a shell, and never got through.

Verified (unlisted path, 2026-12-07, after the fix below): asked to append to `docs/README.md` in
a repo whose only write path was `src/`, the worker got *"Claude requested permissions to write
to ...README.md, but you haven't granted it yet"*, the file was unchanged, and its edit to `src/`
plus its `RESULT.md` in `out/` both succeeded. So the `C:/...` allow rules match on Windows.

### A bare file tool in `--allowed-tools` allows every path (2026-12-07)

- **Symptom.** In the first real job through the Python runner, a Project-mode worker told to
  write only under `src/` also edited `docs/README.md`. `grade_job.py` flagged it as a
  `P1` diff-scope breach, severity H. The same brief through the old PowerShell runner did the
  same, so the hole was not new.
- **Cause.** Both runners passed `--allowed-tools Read Glob Grep Write Edit`. A bare tool name
  there is an allow rule with no path, which matches **every** path and overrides the path-scoped
  allow-list in `settings.json`. Only explicit denies still applied, which is why the read-only
  context dirs held and the earlier verification above passed: it only tested a denied dir, never
  an unlisted one.
- **Fix.** `delegate.py` grants no file tool by name (only `mcp__brave-search` when asked for).
  The tools stay available, because availability comes from not being in `--disallowed-tools`.
- **Rule.** Containment tests must cover an *unlisted* path, not only a denied one.

### Reads are not walled

Claude Code asks no permission for read-only tools. In the same 2026-12-07 test the worker read
and quoted a file outside every working directory. `--read-path` makes a folder visible and
write-denied; it does not hide anything else. Denying reads by default and allowing a list is
not possible either, because deny beats allow. Treat the worker as able to read anything your
user account can.

For `Project` mode the clean-tree requirement is the real safety net — permission rules constrain a
cooperative agent, `git checkout .` handles an uncooperative one.
