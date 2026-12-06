# Changelog

Dates are when a behavior was established on the reference setup. Evidence for each is in
`skills/delegate-local/references/protocol.md`.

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
