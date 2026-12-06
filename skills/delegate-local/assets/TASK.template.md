# <one-line title>

## Goal

<What to accomplish, 1-3 sentences. Concrete and mechanical. If there are N items, say N.>

## Context

<Only what the worker cannot see from the inputs: what this code/document is for, the convention to
match, the term that means something specific here. Two or three lines. Skip if genuinely not needed.>

## Inputs

<Absolute paths only. Never paste file contents here.>

- C:\path\to\file.md — what it is
- C:\path\to\dir\ — what to look for in it

## Constraints

<Permission boundaries, stated positively where possible.>

- Change only <X>. Do not touch <Y>.
- Match the existing <style/format/naming>.
- Stop after <condition>.

## Output contract

<Exact headings, in order. Compliance must be a yes/no question.>

1. `## Summary` — at most 10 lines.
2. `## Findings` — markdown table, columns: File | Line | Issue | Severity.
3. `## Assumptions` — anything you inferred.

## Done when

<The check the worker runs on itself before finishing.>

- All <N> items appear in the table.
- Every row cites a real path:line.
