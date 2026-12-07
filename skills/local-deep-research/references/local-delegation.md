# Delegating per-topic research to a local model via delegate-local

This is what step 4 of SKILL.md means by "delegate research." No Agent-tool subagents are
involved here — you (the model reading SKILL.md right now) invoke `delegate-local` directly from
your shell tool (bash or PowerShell), once per confirmed topic. Each invocation launches a real, separate Claude
Code harness running against a local model, with real Read/Glob/Grep/Write/Edit tools plus a
Brave Search MCP server — not a raw completion call. It genuinely does the topic's research: web
search, reading page content, scoring, filing, and writing the summary.

Why the local model and not you: this is real but mechanical-ish work — search, extract, score against a
clear rubric, file with exact formatting — and it doesn't need your full reasoning weight. That's
better spent on the topic decomposition you already did and the final synthesis waiting in step 5.
It's also free: local inference costs no cloud tokens, only wall-clock time.

## 1. Compose the brief, per topic

Read `assets/topic-task.template.md` and fill in every `{{PLACEHOLDER}}`:

| Placeholder | Value |
|---|---|
| `{{TOPIC_NAME}}`, `{{TOPIC_SLUG}}` | from `PLAN.md` |
| `{{TOPIC_RATIONALE}}` | this topic's 1-2 sentence rationale from `PLAN.md` |
| `{{ORIGINAL_QUESTION}}` | the user's question, verbatim |
| `{{OTHER_TOPICS}}` | every OTHER confirmed topic's slug + name (so this topic's job can tag `related_topics` correctly) |
| `{{RETRIEVED_DATE_ISO}}` / `{{RETRIEVED_DATE_COMPACT}}` | today, as `YYYY-MM-DD` / `YYYYMMDD` |
| `{{SKILL_ROOT}}` | absolute path to this skill's own directory |
| `{{ROOT}}` | absolute path to the research root (`research/<slug>-<date>/`) |

Write the filled-in brief to a temp file (anywhere convenient — it's read by the orchestrating
`delegate.py` script on your side, not by the worker, so it doesn't need to be inside any
path you grant the worker read access to).

## 2. Launch, one job per topic, in a tight loop

```
python "$HOME/.claude/skills/delegate-local/scripts/delegate.py" run --name "topic-<slug>" --task-file "<path to that topic's filled-in brief>" --brave-search --read-path "<SKILL_ROOT>/references" "<ROOT>" --async
```

It prints JSON with the job's `JobDir` and `StatusFile`; keep the `JobDir` for steps 3–5.

Notes on the flags:

- **`--brave-search`** is what grants the Brave Search MCP tools (`mcp__brave-search__*`) —
  `brave_web_search` for discovery, `brave_llm_context` for actually reading a page's content
  (this is the worker's equivalent of WebFetch; plain search results are snippets, not enough to score
  or cite from).
- **`--read-path`** — be generous. The worker is running inside a real harness with real Read/Glob/Grep,
  so there's no reason to withhold context out of caution. Grant it the skill's `references/`
  folder (so it can read `frontmatter-schema.md` and `depth-heuristic.md` itself, per the brief)
  and the whole research root (so it can see `PLAN.md` and, incidentally, what sibling topics have
  already filed, which is harmless since it can't write there).
- **No `--write-scope` / `--write-path`** — this leaves the default, `Job` scope: the worker writes
  `sources/*.md` and `summary.md` into its own isolated `<JobDir>/out/` folder (its working
  directory), using the same relative layout the brief describes, not the real topic folder
  directly. `Project` scope (writing directly into the real tree) was tried first and hit a
  bug in the runner's permission-rule generation (an `<ancestor>/*` deny that also covered the
  allow-listed path, fixed 2026-12-07). `Job` scope plus an explicit copy step (below) remains the
  simpler choice: the research root is usually not a clean git repo, which Project mode needs.
- **`--async`** — launch all N topics' jobs in a tight loop, back to back, without waiting on any
  of them. Up to `maxConcurrent` jobs (delegate-local's `config.json`) hold a slot at once; the
  rest wait `QUEUED` — `--async` means creating the next job doesn't block on the previous one, and
  you get all the `JobDir` paths back immediately to poll.

## 3. Wait for completion

Poll each job's `STATUS` file (`<JobDir>/STATUS`) until it reads something other than `PREPARING`,
`QUEUED` or `RUNNING`. Jobs beyond `maxConcurrent` queue for a slot, so expect roughly
ceil(N / maxConcurrent) rounds of a topic's research time — plan for that when telling the user.

**Known issue (seen with the old PowerShell runner; not yet seen with `delegate.py`, which logs
each async runner's own output to `<JobDir>/runner.log`):** launching many `--async` jobs in a
tight back-to-back loop has been observed to leave the last one or two stuck forever — no GPU lock held, no `stream.jsonl`, no
active `claude` process, `out/` empty. The async child process appears to sometimes fail to start
when several are fired off in immediate succession. If a job's `STATUS` stays `QUEUED` or `RUNNING` with an
empty `out/` and no `stream.jsonl` well past a normal topic's research time, check `runner.log`,
then don't keep waiting —
resume it directly and synchronously, which reliably works and lets you see any real error too:

```
python "$HOME/.claude/skills/delegate-local/scripts/delegate.py" resume "<JobDir>"
```

## 4. Copy the results into the real tree

Once a job is `DONE`, copy its output into place — this is on you, not the worker, since it only wrote
into its own isolated job folder:

- every file under `<JobDir>/out/sources/` → `<ROOT>/topics/<slug>/sources/`
- `<JobDir>/out/summary.md` → `<ROOT>/topics/<slug>/summary.md`

## 5. Gate each topic, fix or re-delegate if it fails

For each topic, after copying:

```
python <SKILL_ROOT>/scripts/validate_frontmatter.py "<ROOT>/topics/<slug>"
```

If it fails, look at what kind of failure it is:

- **Mechanical** (a typo'd enum, a missing field, a stale-looking link) — just fix it yourself,
  directly, with the Edit tool on the copied files. They're regular files in the real tree now;
  there's no need to round-trip back through the local worker for something this small.
- **Substantive** (no sources filed at all, citation links pointing at files that were never
  created, summary clearly not grounded in its own sources) — steer the original job to redo the
  affected part, since it reuses the warm session and its prefix cache rather than paying for a
  cold restart:

  ```
  python "$HOME/.claude/skills/delegate-local/scripts/delegate.py" steer "<JobDir>" --prompt "<what's wrong and what to redo>"
  ```

  Then **re-copy** from `<JobDir>/out/` (step 4) before re-running the gate — steering only fixes
  the job's own output, not the copies you already made.

Give this up to 2 rounds per topic; if it's still failing after that, treat the topic like any
other unresolved failure (surface it to the user in step 5-6 of SKILL.md rather than silently
proceeding as if it passed).

A job that came back `FAILED` or `TIMEOUT` (check `<JobDir>\STATUS`) rather than a gate failure on
a `DONE` job is a different problem — read `<JobDir>\stream.jsonl` or `stderr.log` to see what
happened, and `~\.claude-delegate\failures.log` for a compact one-line history across jobs.
