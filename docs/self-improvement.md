# How the skills improve themselves

Both skills are built to get better with use. Two loops do the work. They run at different
speeds, and each one fixes something the other cannot reach:

| Loop | Triggered by | What changes | Where it is defined |
| :-- | :-- | :-- | :-- |
| **A. Correction loop** | A user correction, a failed job, a surprise | The skill's rules: `SKILL.md`, templates, references, scripts, config | "Standing directive" at the top of each `SKILL.md` |
| **B. Evidence loop** | Every graded job, every benchmark run | Which model runs a job (the tier order in `config.json`) | [`ranking-and-grading.md`](ranking-and-grading.md) §4, [`references/grading.md`](../skills/delegate-local/references/grading.md) |

A third input, the **owner override**, sits above both. The person running the setup can pin the
tier order by hand. Loop B then has to earn a change back.

```mermaid
flowchart TB
    J[Delegated job] --> S{STATUS + output}
    S --> G[grade_job.py: auto rows]
    S --> U{User or reviewer<br/>finds a problem?}
    U -->|no| G
    U -->|yes| I[Fix the instance:<br/>re-run, steer, repair]
    I --> R[Fix the rule that allowed it:<br/>SKILL.md, template, script, config]
    R --> P[Record it: judge row in the corpus,<br/>dated gotcha in protocol.md]
    P --> C[Commit instance fix + rule fix together]
    P --> G
    G --> O[(observations.jsonl)]
    B[Benchmarks: tool-eval-bench,<br/>BetterBench] --> O
    O --> T[corpus.py grades]
    T -->|--apply| K[tiers in config.json]
    H[Owner override] -.->|pins tier order| K
    K --> J
```

---

## A. The correction loop: fix the rule, not just the job

**Rule:** a correction is a bug report against the skill. The job is not done when the one bad
output is fixed. It is done when the skill handles that *class* of problem by default next time.

Each step, in order:

1. **Fix the instance.** Re-run, steer the session, or repair the output so work can continue.
2. **Find the rule that allowed it.** Name it: a wrong default, a missing line in the brief
   template, a gotcha the protocol does not mention, a validator that does not check the field.
3. **Change that rule in the same session.** Edit whichever file let it happen:

   | Skill | Files a fix usually lands in |
   | :-- | :-- |
   | `delegate-local` | `SKILL.md`, `assets/TASK.template.md`, `assets/SYSTEM.md`, `references/protocol.md`, `references/grading.md`, a script, `config.json` |
   | `local-deep-research` | `SKILL.md`, `assets/`, `references/frontmatter-schema.md`, `references/depth-heuristic.md`, `scripts/validate_frontmatter.py` (with a test) |

   Never work around a wrong rule silently. Either change it or leave it as it is.
4. **Record it.**
   - A `source: "judge"` row in the corpus for the job, so loop B sees what a script could not.
   - A dated entry under "Gotchas" in `references/protocol.md` when it is a new failure mode. The
     date says when the behaviour was established on the reference setup.
   - A `CHANGELOG.md` line when the change is user-visible.
5. **Commit both fixes together.** One commit holds the instance fix and the rule fix. History
   then shows each rule next to the incident that produced it.

### Prefer walls to words

When choosing *which* rule to change, prefer a mechanical check over more prose. The earlier
graded corpus shows why (see "What the earlier corpus taught" in `references/grading.md`). The
model corrected its own mistakes every time it could *see* them, but instructions alone did not
stop drift. In order of strength:

1. **A wall**: a permission deny, no shell, Project mode's clean tree. The wrong action is
   impossible.
2. **A gate**: a validator or a `Done when` check the worker or reviewer must run. The wrong
   output is caught.
3. **A sentence** in the brief or `SKILL.md`. It is a request, not a guarantee.

### Worked example: the subtree deny (2026-12-07)

- **Symptom.** A Project-mode job ended early with every Write and Edit denied, though the paths
  were in `-WritePaths`.
- **Instance fix.** The brief was split and the job re-run once the runner was fixed.
- **Root cause.** The runner added a `<ancestor>/*` deny for every ancestor of each write target,
  to block stray writes beside it. Claude Code matches `/*` against the whole subtree, and deny
  beats allow, so the deny also covered the write targets.
- **Rule fix.** The ancestor denies were removed from `Invoke-LocalDelegate.ps1`, with a comment
  saying why. `docs/architecture.md` now explains why ancestors need no deny: an unlisted path
  raises a prompt, which a non-interactive session counts as a denial.
- **Record.** A dated gotcha in `references/protocol.md` ("A `<dir>/*` deny covers the whole
  subtree").

---

## B. The evidence loop: grades reorder the tiers

Loop A changes the rules. Loop B changes **which model** the rules run on, based on accumulated
evidence instead of one bad day:

1. **Grade every job.** `grade_job.py <JobDir> --append` writes the auto rows (result written,
   contract headings, wall clock, permission denials, diff within write paths, claim accuracy,
   edit reliability). The reviewer adds judge rows for what a script cannot see.
2. **Add benchmarks.** `corpus.py ingest-tooleval` and `ingest-betterbench` add tool-calling
   accuracy and decode speed.
3. **Read the table.** `corpus.py grades` combines behaviour (judge rows weighted ×3) and
   tool-eval into a quality score and a letter grade. Any high-severity breach caps a model at D.
   Below `grading.minObservations` (default 20) the grade is marked provisional.
4. **Apply it.** `corpus.py grades --apply <config.json>` rewrites `tiers.default` (by grade, then
   evidence, then speed) and `tiers.fast` (grade C or better, by speed). It writes a backup first
   and leaves `tiers.long` alone.

Re-run `grades` before changing tier order by hand, and after any model, quant or engine
upgrade. The formula and ranking rule are in [`ranking-and-grading.md`](ranking-and-grading.md) §4.

---

## The owner override

The grade table suggests a tier order. The owner decides it. When experience disagrees with the
table, for example a model that grades well on single jobs but keeps failing a particular kind of
work, the owner can pin the order by hand:

1. Edit `tiers` in `~/.claude-delegate/config.json`. Keep a backup, as `--apply` does.
2. Set `maxConcurrent` to what the pinned model's server can actually run in parallel.
3. Record why, as a judge row against the demoted model, so the evidence loop sees the reason.
4. Do not run `grades --apply` again until the owner promotes the model back. `--apply` would
   overwrite the pin.

A pinned order is a temporary hold, not a verdict. The demoted model gets its place back through
graded jobs on the same kind of work, plus the owner's say-so.
