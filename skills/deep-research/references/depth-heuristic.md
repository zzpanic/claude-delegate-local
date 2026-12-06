# Depth-tuning heuristic

How much to search for one topic isn't a fixed number — a topic with a clear, well-documented
answer might be covered by 3 sources; a contested or fast-moving topic might need more searching
before you can say anything with confidence. Judge it the same way a person doing real research
would: keep going while you're still learning something new and stop once more searching is
just re-confirming what you already know.

## Round 1 (always runs)

Generate 3 search phrases for the topic:
- one direct/literal phrasing of the topic
- one synonym/alternate-terminology rephrasing (different words, same intent)
- one adjacent-angle phrasing that approaches it from a different direction (e.g. "criticism of
  X", "X vs alternatives", "X 2026 update" — pick whichever angle actually suits the topic; don't
  force a template that doesn't fit)

Run WebSearch for each phrase. Take the top 2-3 results per phrase, dedupe URLs across phrases,
and WebFetch up to ~6 total pages. For each fetched page, score `relevance_score` and
`answers_topic` against *this topic* (see `frontmatter-schema.md`). File anything with
`relevance_score >= 0.5` or `answers_topic != none`.

## After every round, check the stop condition

**Covered** — stop searching this topic, move on to cross-referencing — if either is true:
- at least one filed source has `answers_topic: full`
- at least two filed sources have `answers_topic: partial` **and** they clearly corroborate each
  other on the topic's core claim (not just topically adjacent — they need to actually agree on
  the same underlying fact or conclusion)

**Not covered, and rounds so far < 4 (hard cap)** — run another round: 2-3 phrases, deliberately
different from every phrase already tried on this topic. Pick a reason for the new phrasing based
on what went wrong last round:
- results were off-topic or too thin → broaden the phrasing
- results were too generic / drowned out by unrelated noise → narrow with a qualifier (year,
  product name, jurisdiction, version)
- results all came from the same kind of source (e.g. all news aggregation, no primary docs) →
  deliberately target a different source type

**Not covered, and rounds == 4** — stop regardless; this is the safety valve against runaway
searching. File whatever you found. Set the topic summary's `status` to `partial` if at least one
relevant-but-partial source exists, otherwise `insufficient`. Record what's actually missing in
`gaps` — don't write a confident-sounding summary over thin coverage. A short, honest
"insufficient" is far more useful downstream than a padded "complete."

## Corroboration score

Computed once per topic, after searching stops, over that topic's own filed sources only — this
is the deliberate, practical substitute for a true PageRank-style authority score (which would
need a real link graph between the sources, which we don't have). The idea: a source that several
other independent sources agree with is more trustworthy than one that stands alone.

```
corroboration_score(S) = (# other filed sources in this topic whose content you judge to
                           support/agree with S's key claim)
                          / (total filed sources in this topic - 1)
```

If the topic has only one filed source, there's nothing to corroborate against — set
`corroboration_score: 0.0` (never leave it out or null; a missing/null value breaks a numeric
Dataview filter silently, the same failure mode the schema doc warns about for other fields).

This is also exactly the same judgment you're making while writing the topic summary's
agreements/conflicts/gaps — do it once, use the result for both.
