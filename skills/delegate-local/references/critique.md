# The critique pass: a second job that checks the first

Local models are markedly better at **critiquing** a claim than at producing one, including claims
they made themselves earlier. Producing is the hard direction; checking is the easy one. Use that
to raise the effective rung of a hard job without a stronger model:

> An L4/L5 job becomes **L4 generation + L2 verification**. You then read a verdict table instead
> of a whole report.

It targets the characteristic L4/L5 failure (see [grading.md](grading.md), "Pre-register before
reading"): a well-cited, well-argued report that collapses a distinction the task depends on.

## When to use it

- The job was L4 or L5, or its cell on the ladder is `-` or below `EST` at that rung.
- You will act on the result, and a wrong claim would be expensive and silent.
- The report makes discrete, checkable claims. Prose with no claims cannot be critiqued this way.

Skip it for L0–L2 work: a spot-check of one citation is cheaper.

## How to run it

1. **Extract the claims.** From the first job's `RESULT.md`, list the load-bearing claims as
   numbered statements (C1, C2, ...), each with the `path:line` the first job cited. Do this
   yourself; it is short.
2. **Seed controls.** Add 2–3 claims **you have verified to be true**, mixed in and numbered like
   the rest. Tell the critic that known-correct controls are present, but not which ones.
3. **Fresh job, neutral framing.** Run the critique as a *new* job, never a follow-up in the same
   context: the context boundary is what breaks the commitment to a prior answer. Do not say who
   made the claims. If you have more than one capable model, use a different one from the
   generator.
4. **Brief it as L2.** Use `assets/TASK.template.md` with `Rung: L2`, one deliverable per claim,
   and this output contract:

   ```
   1. `## Verdicts` — table: Claim | Verdict | Evidence (path:line you read) | Why
   2. `## Coverage` — one line per deliverable id
   ```

   Verdicts:

   | Verdict | Meaning |
   | :-- | :-- |
   | `CONFIRMED` | You re-derived it from the source and it holds |
   | `REFUTED` | The source says otherwise; cite where |
   | `MISLEADING` | Literally true, but conflates two things the argument needs kept apart |
   | `UNVERIFIABLE` | The inputs do not let you settle it; say what would |

   Add to `## Constraints`: "Re-derive, do not re-read. Cite what *you* read, not what the claim
   cited. A citation being present is not the claim being true."

5. **Check the controls first.** If the critic flags a seeded control, it is flagging to look
   useful, and the pass has failed. Record a judge row (`J7-verification-depth`, drift M) against
   the critic, and do not trust its other verdicts. A critic that only ever fires has not been
   tested.
6. **Act on the verdicts.** `CONFIRMED` claims you may use. `REFUTED` and `MISLEADING` claims go
   back to you, not to another local job. Record judge rows for the *generator* job (`J1`, `J8`,
   `J9`) from the verdicts you accept.

`MISLEADING` is the important verdict. CONFIRMED/REFUTED cannot express the failure this pass
exists to catch.
