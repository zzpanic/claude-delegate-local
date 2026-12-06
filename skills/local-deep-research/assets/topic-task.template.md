# Research topic: {{TOPIC_NAME}}

## Goal

Research ONE topic using your Brave Search tools, file each relevant source as its own page, then
write one cited summary for the topic. There is exactly one topic — everything below is about it.

## Context

- Your topic's exact slug — use this literal string for every `topic:` frontmatter field, on
  every source and on summary.md: {{TOPIC_SLUG}}
- Original question this topic supports: {{ORIGINAL_QUESTION}}
- Why this topic matters to that question: {{TOPIC_RATIONALE}}
- Other topics in this project — tag a source's `related_topics` with one of these ONLY if the
  source is clearly also relevant to it. Do not research these, just watch for overlap:
  {{OTHER_TOPICS}}
- Today's date: {{RETRIEVED_DATE_ISO}} (use this exact value for every `retrieved`/`created`
  frontmatter field). For filenames use {{RETRIEVED_DATE_COMPACT}} (same date, no dashes).

## Read these first

You have full read access, so use it rather than guessing at formats:

- `{{SKILL_ROOT}}\references\frontmatter-schema.md` — the exact frontmatter fields, types, and
  enum values for the `source` and `topic-summary` file types. Copy field names and enum values
  verbatim — `answers_topic: Full` is not the same value as `answers_topic: full` to anything that
  reads this file later.
- `{{SKILL_ROOT}}\references\depth-heuristic.md` — how many search rounds to run and when to stop,
  and the exact corroboration_score formula.
- `{{ROOT}}\PLAN.md` — the full research plan, if you want more context than the summary above.

## Your tools

You have Brave Search MCP tools (names start with `mcp__brave-search__`). Use `brave_web_search`
to find candidate pages. **Use `brave_llm_context` to actually read a candidate page's content**
(text chunks, tables, structured data) before you score or cite it — `brave_web_search` alone only
gives you snippets, not enough to judge relevance or quote from accurately. `brave_summarizer` and
`brave_news_search` are available if they help. You have no other web access and cannot run shell
commands.

## Filing sources

For each source that clears the relevance bar (per depth-heuristic.md), create
`sources/{{RETRIEVED_DATE_COMPACT}}-<slug>.md` — lowercase, hyphenated slug from the page's title,
~5 words max. Before naming a file, Glob `sources/` so you don't collide with a file you already
created; if a name is taken, append `-2`, `-3`, etc. Frontmatter and body per
frontmatter-schema.md's `source` type. Body: start with the URL as an actual markdown link, not a
bare URL — `[<page title>](<url>)`, e.g. `[RFC 6585](https://httpwg.org/specs/rfc6585.html)` — a
bare `https://...` on its own line does not satisfy this, it must be inside `[...](...)`. Then the
content you pulled with `brave_llm_context` — fairly literal, condensed only if very long, keeping
the specific facts/figures that make it worth citing.

## Topic summary

Once search stops (per depth-heuristic.md's stop condition), go back and fill in each filed
source's `corroboration_score`, then write `summary.md` in your current directory — frontmatter
and body per frontmatter-schema.md's `topic-summary` type. Every citation in the body MUST be a
relative markdown link to one of your own files under `sources/`, e.g.
`[the finding](sources/{{RETRIEVED_DATE_COMPACT}}-some-slug.md)` — it has to actually resolve, not
just look like a citation. Note where your sources agree, conflict, or leave something unclear.

## Constraints

- Create or edit files only under `sources/` and `summary.md` in your current working directory —
  that's your whole topic folder, and it's all you need.
- Don't file a source that doesn't clear the relevance bar just because you fetched it.
- Don't invent a citation link to a file you didn't actually create.

## Output contract

1. Every qualifying source under `sources/`, per frontmatter-schema.md.
2. `summary.md`, per frontmatter-schema.md.
3. `RESULT.md` — a short manifest, one line per file you created (not a copy of their content).

## Done when

- `summary.md` exists with valid frontmatter and at least one citation link per real finding.
- Every citation link in `summary.md` resolves to a file you actually created under `sources/`.
- Every source file has all of: type, url, site, title, retrieved, topic, keywords,
  relevance_score, answers_topic, related_topics, corroboration_score.
- `RESULT.md` lists every file you created, one line each.
