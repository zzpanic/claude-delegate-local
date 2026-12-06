# Triage last night's service logs

## Goal

Classify every ERROR line in the three log files below into an incident. There are three files;
cover all three. Produce one table row per distinct incident, not per line.

## Context

`svc-a` is an HTTP API; `svc-b` is its queue worker. A "retry storm" here means more than 20
`RetryableError` lines within one minute.

## Inputs

- C:\logs\svc-a\2026-12-05.log — API log
- C:\logs\svc-b\2026-12-05.log — worker log
- C:\logs\svc-b\2026-12-05.1.log — worker log, rotated

## Constraints

- Read only. Do not quote more than one log line per incident.
- If an error's cause is unclear, put "unknown" in the Cause column; do not guess.

## Output contract

1. `## Summary` — at most 8 lines: incident count, worst incident, time window.
2. `## Incidents` — markdown table, columns: # | First seen | Last seen | Service | Count | Cause | Example (path:line).
3. `## Assumptions` — anything you inferred.

## Done when

- All three files were read (list them under Assumptions if any could not be).
- Every incident row cites a real path:line.
