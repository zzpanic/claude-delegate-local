---
name: local-deep-research
description: >-
  Runs a structured, cited, multi-topic research workflow: decomposes a question
  into discrete topics, confirms scope with the user, delegates web research per
  topic to a local model (via delegate-local, not cloud subagents) that searches, scores, and
  files individual sources with validated frontmatter, then synthesizes a final
  cited report. Use this whenever the user asks a broad or open-ended research question that
  benefits from being broken into sub-topics and needs a durable, citable record
  of sources on disk (Obsidian/Dataview-queryable) — not a single quick WebSearch
  answer. Trigger on requests like "research X for me", "look into X and write it
  up", "I need a report on X", "investigate X thoroughly", or "compare X and Y
  in depth" — even if the user never says "deep
  research" explicitly. Do not use this for a single factual lookup answerable
  with one search.
---

# Deep Research

## Standing directive: fix the rule, not just the report

**This workflow is self-improving — fix the architecture, not just the instance.** When the user
flags a misfiled source, a wrong score, a topic split that missed the point, a frontmatter field
that does not query the way they need, or anything these rules did not anticipate, the job is not
done when that one item is fixed. It is done when **this skill (and the affected template,
schema or validator) is updated so the same class of problem is handled by default next time**.
Treat every correction as a bug report: patch the instance *and* the rule in the same session
(`SKILL.md`, `assets/`, `references/frontmatter-schema.md`, `references/depth-heuristic.md`, or
`scripts/validate_frontmatter.py` with a test), and commit both if the skill is under version
control. If a rule is wrong or missing, change it here; do not work around it silently. This is
a standing directive, not an optional nicety.

## What this produces

A folder on disk, not a chat answer:

```
research/<query-slug>-<YYYYMMDD>/
├── PLAN.md                 # topic breakdown + rationale
├── REPORT.md                # the deliverable: final cited answer
└── topics/
    └── <topic-slug>/
        ├── summary.md       # cited synthesis for this topic
        └── sources/
            └── YYYYMMDD-slug.md   # one file per source actually used
```

Every citation is a real, clickable trail: a claim in `REPORT.md` links to the topic `summary.md`
that supports it, which links to the specific `sources/*.md` file, whose body links to the
original URL. Anyone — including you, later, in a different conversation — can click all the way
down to the original page to check a claim. Every file also carries YAML frontmatter (schema in
`references/frontmatter-schema.md`) so the whole research folder is queryable with Obsidian's
Dataview plugin: list every source below a relevance threshold, every topic still partial, every
source from a given site, etc.

## The flow, at a glance

1. Decompose the question into topics (you do this)
2. Confirm scope with the user — **required, not skippable**
3. Scaffold the workspace
4. Delegate research — one `delegate-local` job per topic, running on a local model
5. Final synthesis — you read only the topic summaries, write `REPORT.md`
6. Final validation gate — **required, not skippable**

Read `references/frontmatter-schema.md` before writing any frontmatter yourself — the worker will read
it too, but you're the one writing `PLAN.md` and `REPORT.md`'s frontmatter directly.

## 1. Decompose the question into topics

Think about what actually needs to be understood to answer the question thoroughly, then break
it into a handful of discrete topics — usually 3-6. For each candidate topic, explicitly ask
yourself: would researching this meaningfully move the needle on answering the original question?
If a topic doesn't clearly earn its place, don't include it just for coverage's sake — every topic
becomes a real local research job that takes real wall-clock time, so padding the list is real
wasted time, not free thoroughness.

Create the workspace and a `PLAN.md` stub:

```
python <skill>/scripts/init_research.py new "<the user's question, verbatim>"
```

This prints the research root path — capture it, you need it for everything else. Fill in
`PLAN.md`'s topic breakdown section: each topic's slug, human-readable name, and your 1-2
sentence rationale for why it matters. This is exactly what you show the user next.

## 2. Confirm scope with the user — do not skip this

Present the topic list from `PLAN.md` to the user in plain conversation (or via a structured
question if you want explicit accept/edit options) and ask them to confirm it or adjust it.

This is a required gate, not a courtesy. The entire point of writing the plan before searching is
so a human can redirect scope while it's still cheap to change — before several local research jobs
have already spent real time on the wrong angle. Do not proceed to step 3 until you get
an explicit go-ahead, an edited topic list, or something unambiguously equivalent to "yes, go." A
vague non-answer or a changed subject is not confirmation — ask again or ask what they'd prefer.

**Exception:** if you're running in a context with genuinely no way to receive a human response
(for example, a non-interactive harness driving this skill end-to-end with no one present to
answer), state the topic breakdown as you normally would, note explicitly that you're proceeding
without confirmation because no human is available to respond, and continue. This keeps the skill
from hanging forever in automated contexts — but treat it as a real exception, not the default
path, and never invoke it just because confirming feels like friction.

If the user edits the topic list, update `PLAN.md`'s breakdown section to match before moving on.

## 3. Scaffold the workspace

Once topics are confirmed, lock them in and create each topic's folder:

```
python <skill>/scripts/init_research.py topics "<root>" "topic-slug-a,topic-slug-b,..."
```

This rewrites `PLAN.md`'s `topics`/`topic_count`/`status` fields to match what was actually
agreed and creates `topics/<slug>/sources/` for each. Topic slugs must already be slugified
(lowercase, hyphenated) — use `scripts/slugify.py "<topic name>"` if you need to generate one.

## 4. Delegate research — one delegate-local job per topic

For each confirmed topic, run one job on the local model via the `delegate-local` skill
(`~/.claude/skills/delegate-local`), by running its `delegate.py` from your shell tool — not the Agent tool. Full
mechanics, the exact brief template, and the launch/poll/copy/gate sequence are in
`references/local-delegation.md` — read it now if you haven't, it's short and covers the flags that
actually matter (`--brave-search` for the web-search MCP tools, generous `--read-path`, `--async`).

Why the local model and not a Claude subagent: this is real but mechanical-ish work — search,
read a page, score it against a clear rubric, file it with exact formatting — and it doesn't need
your full reasoning weight. That weight is better spent on the topic decomposition you already did
and the final synthesis in step 5. It also costs no cloud tokens, only local wall-clock time.

Launch all N topics' jobs back to back (don't wait on one before creating the next), then poll
until each is `DONE`. Up to `maxConcurrent` of them (delegate-local's `config.json`) run at once;
the rest wait `QUEUED`, so expect roughly ceil(N / maxConcurrent) rounds of a topic's research
time — factor that into what you tell the user about timing. Once a job is `DONE`, copy its output from the job's isolated folder into
the real `topics/<slug>/` tree, then gate it (`validate_frontmatter.py` scoped to that topic
folder) — fix small mechanical issues yourself, or steer the job to redo anything substantive, per
`local-delegation.md`'s retry budget.

If any topic ends up `insufficient`, or still fails the gate after its retry budget, tell the user
about it now rather than silently folding it into the report as if everything went fine.

## 5. Final synthesis — write REPORT.md

Read **only** `topics/*/summary.md` — never the raw source files directly. The whole point of the
per-topic synthesis step is so you don't have to re-read every fetched page yourself; trust the
summaries the same way you'd trust a colleague's write-up, and go to a specific source file only
if you need to double-check a particular claim.

Write `REPORT.md` at the research root: frontmatter per `references/frontmatter-schema.md`'s
`report` type, body answering the original question with citations as relative markdown links
down the chain (to topic summaries, or directly to source files for specific claims — whichever
reads more naturally). Represent partial or insufficient topics honestly in both the prose and
the `topics_partial`/`confidence` frontmatter fields — a report that quietly smooths over thin
coverage is worse than useless, because it looks authoritative when it isn't.

If you're running as a subagent yourself (e.g. under an eval harness) and the Write tool refuses
`REPORT.md` because it reads as a "report" a subagent shouldn't be producing — that guardrail is
aimed at subagents freelancing meta-summaries, not at this skill's actual required deliverable.
Work around it with `Bash`/heredoc instead. If you do, **quote the heredoc delimiter**
(`<<'EOF'`, not `<<EOF`) — an unquoted heredoc lets the shell interpret backticks and `$` inside
the markdown content (mangling any code fences or literal `$` you're quoting from a source),
which is silent and easy to miss until someone opens the file.

## 6. Final validation gate — do not skip this either

```
python <skill>/scripts/validate_frontmatter.py "<root>"
```

This checks every file in the tree: required frontmatter fields present and correctly typed,
enum values exact, source filenames consistent with their `retrieved` date, every citation link
in `summary.md`/`REPORT.md` actually resolving to a file that exists. If it fails, the errors are
almost always mechanical (a typo'd enum, a stale link after a rename) — fix them and re-run. Only
a clean pass means the research is actually complete; don't tell the user it's done before this
passes.

## Reference files

- `references/frontmatter-schema.md` — the full YAML schema for all four file types. Read before
  writing any frontmatter yourself; the worker reads its own copy via `--read-path`.
- `references/depth-heuristic.md` — the search-depth stop condition, hard cap, and the
  corroboration-score formula. The worker reads this itself too.
- `references/local-delegation.md` — the mechanics of step 4: composing the brief, the exact
  `delegate-local` invocation, polling, and the gate-and-steer loop. Read before step 4.

## Scripts

| Script | Purpose | Invoked by |
|---|---|---|
| `scripts/init_research.py new "<query>"` | Create the research root + `PLAN.md` stub | you, step 1 |
| `scripts/init_research.py topics "<root>" "<slugs>"` | Lock in confirmed topics, scaffold folders | you, step 3 |
| `scripts/slugify.py` | Slug/filename generation, collision-safe | you |
| `scripts/validate_frontmatter.py "<path>"` | The frontmatter gate — full tree or one topic folder | you, per topic (step 4) and final sweep (step 6) |
| `~/.claude/skills/delegate-local/scripts/delegate.py` | Launches the per-topic worker job | you, step 4 |
