# Changelog

Dates are when a behavior was established on the reference setup. Evidence for each is in
`skills/delegate-local/references/protocol.md`.

## 1.3.0 — 2026-12-07 (rung ladder, coverage, critique: imported from opencode-delegation)

Ported the method of the separate `opencode-delegation` skill (headless `opencode run`
delegation, Linux) onto this harness. Its ledger and scores were not imported.

- **Rung ladder.** Briefs carry `Rung: L0..L5` (task shape: retrieve, summarise, compare,
  spec→change, design, judge+act). `grade_job.py` tags every row with it (new optional corpus
  field `rung`), and `corpus.py ladder` prints model × effort × rung pass/attempt cells: 3 passes =
  `EST`, 2 fails = `CLOSED`, `^` = implied by a pass at a lower effort, `-` = unprobed.
  Walk-up rules in `references/grading.md`.
- **Coverage is auto-graded.** Briefs number deliverables (`## Deliverables`, D1, D2, ...) and the
  worker ends `RESULT.md` with a `## Coverage` block. `C3-item-coverage` is now auto: a missing
  block or a silently absent id = drift M; not-done without a reason = drift L.
- `TASK.template.md` and `SYSTEM.md`: rung line, numbered deliverables, coverage block, "cite, do
  not assert", "a wrong premise is a success".
- `references/grading.md`: the ladder, rigour vs capability, the opencode ledger's brief defects
  and their fixes, pre-registering the claim to re-verify.
- New `references/critique.md`: a fresh L2 job that checks an L4/L5 job's claims, with seeded
  known-true controls and a `MISLEADING` verdict.
- Tests for rung tagging, coverage and the ladder.

## 1.2.1 — 2026-12-07 (subtree deny fix, self-improvement doc)

- Runner fix: the per-job `settings.json` no longer denies `<ancestor>/*` for the ancestors of
  write targets. Claude Code matches `/*` against the whole subtree, so the deny also covered
  `out/` and every write target, and a Project-mode job could write nothing. An unlisted path
  already counts as a denial in a non-interactive session. Gotcha added to
  `references/protocol.md`; `docs/architecture.md` updated.
- New `docs/self-improvement.md`: the correction loop, the evidence loop, and the owner override.
- `config.example.json`: `qwen3.8-27b` ranks first in every tier, ahead of `qwen4-35b-a3b`.

## 1.2.0 — 2026-12-06 (rename)

- `deep-research` renamed to **`local-deep-research`**: Anthropic ships a built-in skill named
  `deep-research`, and two skills with one name and overlapping triggers make it unpredictable
  which one runs. Install with `-Skills local-deep-research`; remove an older
  `~/.claude/skills/deep-research` copy of this skill by hand.
- Text is model-neutral (`references/local-delegation.md`, `assets/topic-task.template.md`).
- Lint pass (ruff) on all Python scripts.
- Both skills carry a standing directive: every user correction is a bug report against the
  skill, so fix the instance *and* the rule that allowed it, in the same session, and commit both.

## 1.1.0 — 2026-12-06 (model grading)

- `scripts/grade_job.py`: grades a finished job directory into corpus rows (C1, C2, T1, W1, P1,
  J1, J11). Infrastructure failures are reported and not graded.
- `scripts/corpus.py`: validated append-only corpus (`add`, `check`, `summary`), benchmark ingest
  (`ingest-tooleval`, `ingest-betterbench`), and the per-model grade table (`grades`,
  `grades --apply` to rewrite `tiers.default` / `tiers.fast` with a backup).
- `references/grading.md`: verdict/severity rubric and control catalog ported from the earlier
  local-agent session-review method, plus the drift lessons it taught, turned into brief guidance.
- `grading` section in `config.example.json` (weights, judgeWeight, minObservations, aliases).
- SKILL.md workflow gains step 4, "grade the job"; docs section 4 describes the grade table.

## 1.0.0 — 2026-12-06 (first public packaging)

- Packaged `delegate-local` and `deep-research` as an installable repo with `install.ps1`,
  `config/config.example.json`, docs and tests.
- Removed machine-specific values: hosts, user paths and tokens now come only from
  `~/.claude-delegate/config.json`.
- `-BraveSearchUrl` now defaults to `braveSearchUrl` in config.json (was a hardcoded LAN URL).
- deep-research docs updated for concurrent slots (`maxConcurrent`) and the `QUEUED` status.

## History before packaging

- **2026-12-05** Counting lock (`.gpu.lock.1..N`, `maxConcurrent`), `QUEUED` status, `lockWaitSec`.
  Per-model effort profiles (`models` in config.json) validated before launch. `-Reasoning off`
  maps to `reasoningOffEffort`. Leading YAML frontmatter stripped from briefs. Target model moved
  to Qwen4-35B-A3B.
- **2026-11-25** Effort always sent explicitly (Qwen3.8 rejects the CLI default `high`).
- **2026-11-18** deep-research validator: strict-YAML quoting checks.
- **2026-11-17** Fail fast on Windows PowerShell 5.1 (needs pwsh 7 for `ArgumentList`).
- **2026-08-01** Initial build: isolated `claude -p` worker, Job/Project write scopes, nudge on
  missing RESULT.md, steering, `-CarryFrom` chaining, failures.log, PID-liveness lock.
