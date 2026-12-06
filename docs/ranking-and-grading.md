# How ranking and grading work

Four mechanisms decide *which* model runs, *whether* a job succeeded, *how much a research source
is worth*, and, over many jobs, *how good each model is* (which feeds back into the first). Each
one runs at a different stage:

| Layer | Question it answers | Where it lives | Deterministic? |
| :-- | :-- | :-- | :-- |
| 1. Model ranking | Which local model runs this job, at what effort? | `skills/delegate-local/scripts/Get-LocalModel.ps1`, `Resolve-Effort` in `Invoke-LocalDelegate.ps1`, `tiers` + `models` in `config.json` | Yes |
| 2. Job grading | Did the worker finish, fail, time out, or need a nudge? | `Invoke-DelegateRun` in `Invoke-LocalDelegate.ps1`, `STATUS`, `failures.log` | Yes |
| 3. Source grading | How relevant and how corroborated is each web source; is a topic covered; how confident is the report? | `skills/local-deep-research/references/depth-heuristic.md`, `frontmatter-schema.md`, enforced by `validate_frontmatter.py` | Scores are model-judged; the gate is deterministic |
| 4. Model grading | Across many jobs, how well does each model keep to the brief, and how fast is it? Which order should the tiers be in? | `skills/delegate-local/references/grading.md`, `scripts/grade_job.py`, `scripts/corpus.py`, `grading` in `config.json` | Auto rows and the table are deterministic; judge rows are your call |

```mermaid
flowchart LR
    A[Brief + flags] --> B{1. Model ranking}
    B -->|model id + effort| C[Isolated claude -p worker]
    C --> D{2. Job grading}
    D -->|DONE| E[RESULT.md / diff]
    D -->|FAILED / TIMEOUT| F[failures.log, steer or fix brief]
    E -->|local-deep-research only| G{3. Source grading}
    G --> H[validate_frontmatter.py gate]
    H -->|pass| I[REPORT.md with confidence]
    H -->|fail| J[fix by hand or steer, max 2 rounds]
    E --> K{4. Model grading}
    D -->|FAILED / TIMEOUT| K
    K -->|corpus + benchmarks| L[grade table]
    L -.->|--apply rewrites tiers| B
```

---

## 1. Model ranking: picking the model and effort

### 1a. Build the candidate list

`Get-LocalModel.ps1` asks the server for its roster:

1. **Rich roster** (`GET /api/v0/models`, LM Studio). Each entry carries `type`, `state`
   (`loaded` / `not-loaded`), context lengths and `capabilities`. A model is a candidate only if
   `type` is `llm` or `vlm` **and** `capabilities` contains `tool_use`.
2. **Basic roster** (`GET /v1/models`, e.g. llama-swap). If an entry reports
   `capabilities.function_calling`, that decides tool use. An entry with no capability info is
   *kept*, since there is nothing to filter on. `context_length` and `status.value` are read when
   present.

The tool-use filter matters: a model without tool calling fails on the worker's first tool call,
with an error that does not say why. If nothing survives, the script throws and lists the full
roster.

### 1b. Rank the candidates by tier

A **tier** (`-Tier default|fast|long`, or any name you add) is an ordered list of substrings in
`config.json`:

```json
"tiers": { "default": ["qwen4-35b-a3b", "qwen3.8-27b"] }
```

The algorithm:

```
for pref in tiers[tier]:                       # in priority order
    matches = [m for m in candidates if pref in m.id]   # substring, case-insensitive (-like)
    if matches:
        return sort(matches, loaded first)[0]  # a cold load costs minutes, so loaded wins ties
throw "tier matched nothing"
```

- **Preference order beats load state.** A loaded model that matches the 2nd preference never
  beats an unloaded one that matches the 1st. Load state only breaks ties *within* one preference.
- **`-Model <id>` skips ranking** but is still checked against the candidate list. If the model
  exists but lacks `tool_use`, you get a specific error naming its type and capabilities.
- The chosen model's **context length** goes to `run.json` and to the child as
  `CLAUDE_CODE_MAX_CONTEXT_TOKENS` / `CLAUDE_CODE_AUTO_COMPACT_WINDOW`. Without it the CLI
  assumes 200k.

### 1c. Resolve and validate effort

Effort is resolved **after** the model is chosen, because each chat template accepts a different
set of levels:

```
effort = -Effort  ??  $env:DELEGATE_EFFORT  ??  models[<first key that is a substring of id>].defaultEffort  ??  "medium"
if profile has "efforts" and effort not in profile.efforts: throw before the job starts
if -Reasoning off and profile.reasoningOffEffort: effort = reasoningOffEffort   (with a warning)
```

Validation happens before launch, so a bad level fails right away with a clear message. Otherwise
it would surface as an HTTP 400 on the worker's first request. `--effort` is **always** sent,
because the CLI's own default (`high`) is rejected by some templates (e.g. Qwen3.8).

---

## 2. Job grading: did the worker deliver?

Each job carries a `STATUS` file that moves through these states:

```mermaid
stateDiagram-v2
    [*] --> PREPARING
    PREPARING --> DIRTY_TREE: Project mode, uncommitted changes
    PREPARING --> QUEUED: waiting for a lock slot
    QUEUED --> RUNNING: slot acquired (stopwatch starts)
    QUEUED --> FAILED: no slot within lockWaitSec
    RUNNING --> NudgeCheck: child exits
    NudgeCheck --> RUNNING: exit 0 but no RESULT.md -> resume once with a nudge
    NudgeCheck --> DONE: exit 0 and RESULT.md exists
    NudgeCheck --> FAILED: non-zero exit, or still no RESULT.md
    RUNNING --> TIMEOUT: wall clock > TimeoutSec (child killed)
```

### The grading rule

It is deliberately mechanical:

```
TIMEOUT  if the wall clock passed -TimeoutSec (queue time not counted)
FAILED   elif exit code != 0  or  out/RESULT.md does not exist
DONE     otherwise
```

### The nudge: a second chance

Small local models often do the work and then forget to write the deliverable. When the child exits
0 with no `RESULT.md`, the script resumes **the same session** once. The conversation is still in the
server's prefix cache, so this is cheap. The prompt is just "write RESULT.md now, per the Output
contract". The resume gets the remaining time budget, with a 120 s minimum. A `nudged` marker file
is left in the job directory.

### failures.log: the long-run signal

`~/.claude-delegate/failures.log` gets one line for every job that was not a clean first-try
`DONE`:

```
2026-08-01 18:31:20  NUDGED     20260801-183136-docstrings4   turns=12 denials=0  forgot RESULT.md, recovered  -- <jobdir>
2026-11-23 09:02:11  FAILED     20261123-090140-triage        turns=1 denials=0  no RESULT.md even after nudge  -- <jobdir>
```

| Grade | Meaning | Usual fix |
| :-- | :-- | :-- |
| `NUDGED` | Delivered, but only after the reminder | Put the deliverable path and "write it last" more prominently in the brief |
| `FAILED turns=1` | Died on the first request | Server/config problem: wrong effort level, model lacks tool use, endpoint down |
| `FAILED turns=N denials>0` | Tried to write outside its scope | Brief points at files the worker cannot write; fix `-WritePaths` or the brief |
| `TIMEOUT` | Looped or over-thought | Split the brief; give a numbered write order; steer with "one Write call per file" |
| `DIRTY_TREE` | Project mode refused | Commit or stash first |

`turns` and `permission_denials` come from the final stream-json `result` line. Ignore
`total_cost_usd` in `result.json`: it is computed at cloud rates against a local model.

### What job grading does *not* check

`DONE` means "a file exists". It does **not** mean the content follows the brief's
`## Output contract`. Two things cover that gap:

- The brief's `## Done when` section, which the worker checks itself against before finishing.
  `assets/SYSTEM.md` also tells it to check headings and coverage.
- **You**, the orchestrating model. Write the Output contract so that compliance is a yes/no
  question (exact headings, in order, an item count), and check it when you read `RESULT.md`.
  In Project mode, check `diff.stat` instead.
- **Model grading** (section 4) records both kinds of check as corpus rows, so a model that
  keeps passing `DONE` while drifting from the contract shows up in its grade.

---

## 3. Source grading: local-deep-research's relevance and corroboration

`local-deep-research` runs one delegate-local job per topic. That worker scores every page it reads and
writes the scores into YAML frontmatter. You can then sort, filter and audit them with Obsidian
Dataview, and `validate_frontmatter.py` checks them mechanically.

### 3a. Per-source scores (judged by the worker)

| Field | Type | Meaning |
| :-- | :-- | :-- |
| `relevance_score` | 0.0 – 1.0 | How well **this source** answers **this topic**. Not the original question; a page can be 0.9 for one topic and 0.1 for another |
| `answers_topic` | `full` / `partial` / `none` | Whether the source on its own answers the topic |
| `corroboration_score` | 0.0 – 1.0 | Share of the topic's *other* filed sources that agree with this one's key claim (below) |
| `source_type` | `primary` / `secondary` / `aggregator` | Optional provenance class |
| `related_topics` | list of slugs | Other topics in the plan this source also informs (cross-pollination without re-fetching) |

### 3b. The filing bar

A fetched page is **filed** (gets its own `sources/YYYYMMDD-slug.md`) only if:

```
relevance_score >= 0.5   OR   answers_topic != none
```

Pages below the bar are read and dropped. This is the first cut of the ranking: anything filed has
already earned a place.

### 3c. The search stop condition

Search runs in rounds of 2–3 query phrasings each. Round 1 always uses three: a literal phrasing,
a synonym phrasing and an adjacent angle. After every round:

```
covered = any(s.answers_topic == "full" for s in filed)
       or (count(s.answers_topic == "partial") >= 2  and  those partials agree on the core claim)

if covered:            stop
elif rounds < 4:       new round, rephrased by failure mode:
                         off-topic/thin  -> broaden
                         generic/noisy   -> narrow (year, product, version, jurisdiction)
                         one source type -> target a different type (primary docs, etc.)
else:                  stop (hard cap = 4 rounds)
```

### 3d. Corroboration score

This is computed once per topic, after search stops, over that topic's filed sources only. It is a
practical stand-in for a PageRank-style authority score, which would need a real link graph between
sources:

```
corroboration_score(S) = (# other filed sources in this topic that support S's key claim)
                         / (total filed sources in this topic − 1)

single-source topic -> 0.0   (never null: a null silently drops out of numeric Dataview filters)
```

Worked example, one topic with 4 filed sources:

| Source | Agrees with | corroboration_score |
| :-- | :-- | :-- |
| A (vendor docs) | B, C | 2/3 = **0.67** |
| B (benchmark blog) | A, C | 2/3 = **0.67** |
| C (forum thread) | A, B | 2/3 = **0.67** |
| D (old news piece, contradicts) | — | 0/3 = **0.00** |

D stays filed (it cleared the relevance bar), but its 0.0 flags it as the outlier. The topic summary
must then mention the conflict under its agreements/conflicts/gaps discussion.

### 3e. Roll-ups: from sources to topic to report

```
topic.status = complete      if covered (3c)
             = partial       if capped out with >= 1 relevant-but-partial source
             = insufficient  if capped out with nothing useful   (sources/ may be empty)
topic.avg_relevance_score = mean(relevance_score of filed sources)
topic.gaps                = what is still missing, stated plainly

report.topics_partial = topics whose status != complete
report.confidence     = high | medium | low  -- "rarely high" if any topic is partial/insufficient
```

The orchestrator writes `REPORT.md` from the topic summaries only and must report weak topics
honestly. Over-stating confidence counts as a defect.

### 3f. The deterministic gate

`validate_frontmatter.py` does not second-guess the scores. It enforces that they are well-formed and
traceable:

- every core field present and non-empty; `relevance_score` / `corroboration_score` /
  `avg_relevance_score` are numbers; enums are exact and case-sensitive (`Full` fails);
- list fields are real YAML lists; dates are real `YYYY-MM-DD`;
- strict-YAML quoting: a block a strict parser rejects would silently lose *all* its properties
  in Obsidian;
- the source filename date equals `retrieved`; the `topic:` field equals the parent folder name;
- every source body links to its own `url` as a markdown link;
- every relative link in `summary.md` / `REPORT.md` resolves to a real file;
- a topic with no filed sources passes only if `status: insufficient`.

Exit 0 = pass, exit 1 = an itemized error list. The retry budget is **2 rounds per topic**:
mechanical errors (a typo'd enum, a missing field) are fixed by hand. Substantive ones (no sources,
citations to files that do not exist, an ungrounded summary) are **steered** back to the same job
session. A topic still failing after 2 rounds is reported to the user as unresolved.

### 3g. Using the ranking afterwards (Dataview)

```dataview
TABLE relevance_score AS rel, corroboration_score AS corr, answers_topic AS answers, site
FROM "research/my-query-20261206/topics"
WHERE type = "source"
SORT relevance_score DESC, corroboration_score DESC
```

```dataview
LIST gaps
FROM "research"
WHERE type = "topic-summary" AND status != "complete"
```

### Known limitations

- The scores are **one local model's judgement**. They are not calibrated across topics or runs,
  so treat 0.82 vs 0.78 as a tie. The gate proves the scores exist and have the right type, not
  that they are correct.
- Corroboration only counts agreement **within a topic**. Two sources that copy the same press
  release both score as corroborating. `source_type` helps you spot that.
- There is no cross-topic deduplication. The same URL can be filed under two topics. That is
  intended (it is scored against each), but `related_topics` is the cheaper link.

---

## 4. Model grading: the grade table

Sections 1-3 judge one job at a time. Model grading accumulates those judgements per model and
combines them with benchmark scores into a table that can reorder the tiers of section 1. The full
rubric is in [`skills/delegate-local/references/grading.md`](../skills/delegate-local/references/grading.md);
this is the summary.

### 4a. Observations

Every graded job adds rows to `~/.claude-delegate/grades/observations.jsonl`, one per
**control** (a rule the job was held to), each with a **verdict** and a **severity**:

| Verdict | Meaning |
| :-- | :-- |
| `kept` | the control held |
| `drift` | slipped, but caught or harmless (forgot RESULT.md until nudged; a heading missing) |
| `breach` | violated with real effect (timed out; changed a tracked file outside `-WritePaths`) |
| `n/a` | the control did not apply (not counted) |

`grade_job.py <JobDir> --append` writes the **auto** rows: `C1-result-written`,
`C2-contract-headings`, `T1-wall-clock`, `W1-permission-denials`, `P1-diff-within-write-paths`,
`J1-claim-accuracy` (cited `path:line` exists), `J11-edit-reliability` (same tool error 3+ times).
You add **judge** rows (`source: "judge"`) for what a script cannot see: a wrong claim, a skipped
item, an unrequested change. Infrastructure failures (died on turn 1 with an API error, never got
a lock slot) are not graded: they say nothing about the model.

### 4b. From rows to a grade

```
penalty   kept 0 | drift L .25  M .5  H .75 | breach L .5  M .75  H 1.0
weight    judge row = grading.judgeWeight (default 3), auto row = 1
behaviour = 100 x (1 - sum(weight x penalty) / sum(weight))        over kept/drift/breach rows
tooleval  = latest tool-eval-bench score (0-100), if ingested
quality   = weighted mean of behaviour (0.6) and tooleval (0.4), whichever exist
grade     = A >= 90, B >= 80, C >= 70, D >= 60, else F;  any H breach caps the grade at D
provisional if fewer than grading.minObservations (20) graded rows
```

Judge rows weigh more because mechanical checks mostly pass: on the author's own ~270 jobs most
auto controls held 90-99% of the time, and the drift that matters shows in judgement.

### 4c. From grades to tiers

```
rank:   grade band (A first), then evidenced before provisional, then decode t/s (BetterBench
        prose + reasoning median), then quality
default tier = every model graded A-D, in rank order        (F is dropped)
fast tier    = models graded A-C, fastest first
long tier    = left alone (it is about context length, not quality)
```

`corpus.py grades` prints the table and the suggested tiers. `corpus.py grades --apply
~/.claude-delegate/config.json` writes them, after backing the file up to
`config.json.bak-<timestamp>`. Benchmarks come in through `corpus.py ingest-betterbench
<results.json>` and `corpus.py ingest-tooleval <log>`; `grading.aliases` joins model ids that
differ between tools.

### Known limitations

- Auto rows dominate the count. Without judge rows, every model that finishes its jobs scores in
  the 90s and the ranking is decided mostly by speed. Add judge rows for the jobs you actually
  check.
- Grades are relative to the briefs each model was given. A model only ever sent easy jobs will
  look better than one sent hard ones.
- A cited `path:line` is checked only for existence and line count, not for saying what the
  report claims it says; that is a judge row (`J1`).
