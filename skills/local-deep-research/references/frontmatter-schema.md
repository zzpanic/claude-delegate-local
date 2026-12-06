# Frontmatter schema

Read this before writing frontmatter on **any** file this skill produces. Field names and enum
values must be copied exactly. `answers_topic: Full` or `answers_topic: "full answer"` are not
the same as `answers_topic: full` to a Dataview query filtering on `full` — the source silently
drops out of every query that matters, with no error anywhere. `scripts/validate_frontmatter.py`
enforces this schema mechanically; it is not optional or advisory. Every field listed here as
**core** must be present and non-empty (except where noted that an empty list is valid) or the
gate fails. **extended** fields are filled in when you can determine them — leave them out
entirely rather than guessing or writing a placeholder like `"unknown"`.

All four file types share:
- `type` — the Dataview discriminator. One of `source`, `topic-summary`, `plan`, `report`.
- Dates are real YAML dates (`2026-08-02`), never quoted strings dressed up to look like one.
- List fields are real YAML lists — either inline `[a, b, c]` or block form — never a
  comma-separated string in a scalar field. The gate specifically checks for this mistake because
  it's the easiest one to make by accident and it's invisible until someone runs a Dataview query.

## `source` — one per filed page, at `topics/<topic-slug>/sources/YYYYMMDD-slug.md`

```yaml
---
type: source
url: "https://example.com/article"        # core — the original page
site: "example.com"                        # core — bare domain, no scheme/path
title: "Article title"                     # core
retrieved: 2026-08-02                      # core — the date you fetched it, matches filename
topic: "topic-slug"                        # core — must equal the parent topic folder's name
keywords: ["keyword one", "keyword two"]   # core — a few, not exhaustive
relevance_score: 0.82                      # core — 0.0-1.0, how well THIS source answers THIS topic
answers_topic: partial                     # core — full | partial | none
related_topics: ["other-topic-slug"]       # core — may be [] ; other topics this source ALSO speaks to
corroboration_score: 0.5                   # extended — 0.0-1.0, see depth-heuristic.md
published: 2026-06-15                      # extended — omit if you can't determine it
author: "Jane Doe"                         # extended — omit if you can't determine it
source_type: primary                       # extended — primary | secondary | aggregator
---
```

`relevance_score` and `answers_topic` are judged against **this topic specifically**, not the
user's original question — a source can be a perfect match for one topic and irrelevant to
another. That's exactly what `related_topics` is for: if a source is also clearly relevant to a
different topic in the plan, list it there so the other topic's job (or a human browsing
later) knows to look at it, without re-fetching it.

File only sources that clear a relevance bar (`relevance_score >= 0.5` or `answers_topic != none`
— see `depth-heuristic.md`). Don't file marginal or off-topic results just because you fetched
them.

## `topic-summary` — one per topic, at `topics/<topic-slug>/summary.md`

```yaml
---
type: topic-summary
topic: "topic-slug"                        # core — must equal the parent folder's name
topic_name: "Human-Readable Topic Name"    # core
status: complete                           # core — complete | partial | insufficient
source_count: 5                            # core — how many source files you filed
created: 2026-08-02                        # core
top_keywords: ["keyword one"]              # extended — rollup across this topic's filed sources
avg_relevance_score: 0.71                  # extended — mean relevance_score of filed sources
search_iterations: 2                       # extended — how many search rounds you ran
gaps: ["conflicting figures for 2025 vs 2026"]  # extended — may be [] ; be honest here
---
```

`status` is not a formality — it's what the main model reads to decide whether to tell the user
a topic came up short. `complete` means you found at least one source that fully answers the
topic, or corroborating partial sources. `partial` means you found something relevant but
incomplete. `insufficient` means you searched (up to the depth cap) and came up essentially
empty — that's allowed to happen and is more useful to report honestly than to pad out with
weak sources. A topic with `status: insufficient` is the one case where `sources/` may
legitimately be empty.

## `plan` — exactly one, at `PLAN.md`

```yaml
---
type: plan
query: "the user's original research question"   # core — verbatim
date: 2026-08-02                                   # core
topics: ["topic-slug-a", "topic-slug-b"]           # core — must not be empty once confirmed
topic_count: 4                                     # extended
status: confirmed                                  # extended — draft | confirmed
notes: "one-paragraph rationale summary"           # extended
---
```

`scripts/init_research.py new` writes this with `topics: []` and `status: "draft"`. Once the
user confirms scope, `scripts/init_research.py topics` rewrites `topics`, `topic_count`, and
flips `status` to `confirmed` — don't hand-edit those three fields yourself, let the script do it
so the frontmatter and the actual `topics/` folders can't drift apart.

## `report` — exactly one, at `REPORT.md`

```yaml
---
type: report
query: "the user's original research question"   # core — verbatim
date: 2026-08-02                                   # core
topics: ["topic-slug-a", "topic-slug-b"]           # core — every topic from PLAN.md
confidence: medium                                 # extended — high | medium | low
topics_partial: ["topic-slug-b"]                   # extended — may be [] ; topics that came up short
source_count: 14                                   # extended — total sources cited across the report
---
```

`confidence` should reflect the topic statuses feeding it — if any topic is `partial` or
`insufficient`, this is rarely `high`. Don't inflate it to make the report look more finished
than the underlying research actually was.
