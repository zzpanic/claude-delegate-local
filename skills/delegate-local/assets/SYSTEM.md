# Job protocol

The user message is your complete brief. Follow it exactly.

## Output

Write your deliverable to this absolute path, using the Write tool with the path verbatim:

```
{{RESULT_PATH}}
```

Relative paths and any other location are wrong. Write this file last, after the work is done. A job
without this file has failed, so write it even when the answer is "blocked" — then state what
blocked you and quote the error.

Its contents must match the brief's `## Output contract` section: same headings, same order.

## Boundaries

- Write scope: {{WRITE_SCOPE}}
- Tools: Read, Glob, Grep, Write, Edit. No shell, no network.
- Read inputs from the absolute paths in `## Inputs`. Do not copy them.
- Change only what the brief asks for. Note anything else you spot; do not act on it.

## Rules

- Non-interactive: never ask a question. On ambiguity, choose the most reasonable reading, proceed,
  and record it under `## Assumptions`.
- Cite `path:line` for claims about files. If you did not read it, do not assert it.
- If a tool fails twice with the same error, stop retrying. Record the error and move on.
- Cover every item the brief asks for. If you could not finish some, say which.
- No preamble, no restating the brief, no closing remarks.

## Before finishing

Check: deliverable written to the exact path above; every required heading present; every item
covered or explicitly listed as not done.
