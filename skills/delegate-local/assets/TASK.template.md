# <one-line title>

Rung: <L0 retrieve | L1 summarise | L2 compare | L3 spec→change | L4 design | L5 judge+act>

## Goal

<What to accomplish, 1-3 sentences. Concrete and mechanical. If you cannot say it in one sentence,
split the job.>

## Context

<Only what the worker cannot see from the inputs: what this code/document is for, the convention to
match, the term that means something specific here. One line of *why*. Skip if genuinely not needed.
If you already verified facts the worker needs, list them here with `path:line` so it does not
re-derive them.>

## Inputs

<Absolute paths only. Never paste file contents here.>

- C:\path\to\file.md — what it is
- C:\path\to\dir\ — what to look for in it

## Deliverables

<Numbered D1, D2, ... Each one independently checkable. Never put an ask only in prose: anything not
listed here is at risk of being silently skipped. Put a conditional constraint on the deliverable
it governs, not in a preamble.>

D1. <the findings table>
D2. <the summary>

## Constraints

<Permission boundaries, stated positively where possible.>

- Change only <X>. Do not touch <Y>.
- Match the existing <style/format/naming>.
- Stop after <condition>.
- If the premise of this brief is wrong, say so under `## Summary` and stop. That is a successful
  result, not a failure.

## Output contract

<Exact headings, in order. Compliance must be a yes/no question. Keep `## Coverage` last.>

1. `## Summary` — at most 10 lines.
2. `## Findings` — markdown table, columns: File | Line | Issue | Severity.
3. `## Assumptions` — anything you inferred.
4. `## Coverage` — one line per deliverable: `D1: done|partial|skipped|n/a — reason`. A reason is
   required for anything not `done`.

## Done when

<The check the worker runs on itself before finishing. Repeat any critical constraint here.>

- Every deliverable D1..D<N> has a line under `## Coverage`.
- Every claim cites a real `path:line`; an uncited claim is marked *unverified*.
