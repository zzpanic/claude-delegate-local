# Architecture

## The idea

Your cloud Claude session (the **orchestrator**) stays in charge of planning and judgement. Bulky,
low-judgement work goes to a **worker**: a second `claude -p` process pointed at a local model
through `ANTHROPIC_BASE_URL`. The worker gets a real agent loop with Read, Glob, Grep, Write and
Edit, not a single completion call. The two sides talk only through files:

```mermaid
sequenceDiagram
    participant O as Orchestrator (cloud Claude)
    participant S as delegate.py
    participant L as Local server (/v1/messages)
    participant W as Worker (claude -p, isolated)
    O->>S: run --task-file brief.md --read-path ... [--async]
    S->>L: GET /v1/models (rank + validate model)
    S->>S: job dir, settings.json, run.json, lock slot
    S->>W: spawn with scrubbed env, cwd = job/out
    W->>L: Anthropic Messages API (tool loop)
    W->>W: Read inputs, write out/RESULT.md
    S->>S: grade -> STATUS, nudge if needed, failures.log
    O->>S: read STATUS, then out/RESULT.md (or diff.stat)
```

The design depends on one fact: llama-swap, LM Studio and llama.cpp's `llama-server` serve the
**native Anthropic `/v1/messages` API**, so Claude Code can talk to a local model without a
translation proxy.

## Job directory

Every job gets `~/.claude-delegate/jobs/<yyyyMMdd-HHmmss>-<slug>/`:

```
TASK.md          the brief (steers are appended as "## Correction" sections)
settings.json    per-job permission allow/deny rules
run.json         resolved model, effort, endpoint, paths, git head, timeout, system prompt
out/             the worker's cwd: RESULT.md and any artifacts
stream.jsonl     full stream-json transcript
result.json      final result line (num_turns, usage, permission_denials)
session          session id, for `steer`
nudged           present if the nudge fired
diff.stat, diff.patch, changed.txt   Project mode only
stderr.log       only if non-empty
STATUS           PREPARING | QUEUED | RUNNING | DONE | FAILED | TIMEOUT | DIRTY_TREE
```

The root is deliberately **not** under `~/.claude/`. Claude Code treats that tree as sensitive and
denies writes inside it, so a worker there could never produce its output.

## Isolation: four layers

1. **Tool surface.** A long `--disallowed-tools` list (Bash, WebFetch, Task, ...). Denying a
   tool by bare name removes it from the model's context entirely, which also keeps the prompt
   small for a small model; what reaches the worker is Read, Glob, Grep, Write and Edit. With
   **no shell**, the permission rules cannot be bypassed. No file tool is granted by bare name
   in `--allowed-tools`: a bare name is an allow rule for every path and would override layer 2
   (it did until 2026-12-07; see `references/protocol.md`).
2. **Per-job permissions** (`settings.json`, `defaultMode: default`). An *allow-list* of writable
   paths (`out/` + `--write-path`), plus denies on every read-only context dir. In a
   non-interactive session an unlisted path raises a prompt, and a prompt counts as a denial,
   so the ancestors of write targets need no deny of their own. Rule paths are absolute: `C:/x/y`
   on Windows, `//x/y` on Linux and macOS (a single leading `/` would be read relative to the
   settings file). (An `<ancestor>/*` deny was
   tried and removed: Claude Code matches `/*` against the whole subtree, so it also denied
   `out/` and every write target below the ancestor.)
3. **Scrubbed environment.** Inherited `ANTHROPIC_*` / `CLAUDE_CODE_*` vars are removed, then a
   fixed set is applied: base URL, token, every model alias set to the local id, telemetry and
   auto-memory off, prompt-cache settings, and the real context window. Some flags are
   presence-checked, so they are *removed*, never set to `0`.
**Reads are not walled.** Claude Code asks no permission for read-only tools, so the worker can
read any file the user can, not only `--read-path`. `--read-path` makes a folder a working
directory (visible, write-denied); it does not hide anything else. Containment is for writes.

4. **Git safety net (Project mode).** The script refuses to run on a dirty tree. Afterwards,
   `git diff` is exactly the worker's output and `git checkout .` undoes all of it.

The script never passes `--bare`. It looks ideal, but it reduces the toolset to Edit + Read, so the
worker cannot create files.

## Concurrency

A counting lock: slot files `.gpu.lock.1 .. .gpu.lock.N` (N = `maxConcurrent`, read live).
Claiming a slot is an atomic exclusive create (`O_CREAT | O_EXCL`). Staleness is tested by **liveness of the holder's PID**,
not age, so a killed job never blocks the queue for the full TTL. A job waiting for a slot shows
`QUEUED` and its timeout clock has not started.

## Prompt caching

Three settings keep the worker's system-prompt prefix byte-stable across jobs, so the server's
prefix cache hits:

1. `CLAUDE_CODE_ATTRIBUTION_HEADER=0` removes a per-version fingerprint from the very front.
2. `--exclude-dynamic-system-prompt-sections` moves cwd/env/git out of the system prompt. Every
   job has a different cwd.
3. `ENABLE_PROMPT_CACHING_1H=1`, because the default 5-minute TTL is shorter than a slow local turn.

Steering (`delegate.py steer`) and the nudge both resume the existing session, so they reuse the warm cache
instead of paying for a cold restart.

## Multi-step work

The local model is good at doing and bad at planning. Plan on the cloud side, then turn each step
into its own self-contained brief, and chain them with `--carry-from <previous JobDir>`. That grants
read access to the previous `out/` and tells the worker where the previous step's `RESULT.md` is.

## local-deep-research on top

`local-deep-research` is the main consumer:

```mermaid
flowchart TD
    Q[User question] --> P[Orchestrator: decompose into 3-6 topics, PLAN.md]
    P --> C{User confirms scope}
    C --> T1[delegate-local job: topic 1 + Brave Search MCP]
    C --> T2[delegate-local job: topic 2]
    C --> T3[delegate-local job: topic N]
    T1 & T2 & T3 --> V[copy out/ into topics/slug/, validate_frontmatter.py per topic]
    V --> R[Orchestrator reads ONLY summary.md files, writes REPORT.md]
    R --> G[validate_frontmatter.py on the whole tree]
```

Scoring and gating are covered in [ranking-and-grading.md](ranking-and-grading.md).
