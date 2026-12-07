# Configuration

All runtime configuration is in `~/.claude-delegate/config.json`. `install.py` creates it from
[`config/config.example.json`](../config/config.example.json). Keys starting with `_` are comments.
Model ids, hosts and tokens are hardcoded nowhere else.

| Key | Default (example) | Read | Purpose |
| :-- | :-- | :-- | :-- |
| `baseUrl` | `http://localhost:1234` | per job | Inference server. Must serve native Anthropic `/v1/messages`. Precedence: `--base-url` > the `DELEGATE_BASE_URL` environment variable > `baseUrl` > first reachable `fallbackBaseUrls` entry |
| `fallbackBaseUrls` | `[...]` | per job | Probed (`GET /v1/models`, 5 s) only when no explicit URL is set |
| `authToken` | `local-not-a-secret` | per job | Passed to the child as `ANTHROPIC_AUTH_TOKEN` and `ANTHROPIC_API_KEY`. Copied into each job's `run.json`, so do not put a real cloud key here |
| `defaultTimeoutSec` | `900` | per job | Wall-clock budget once a slot is held. There is no turn cap in the CLI; this is the only runaway guard |
| `lockTimeoutSec` | `1800` | per job | Age after which an *unparseable* lock file is considered stale (normal locks use PID liveness) |
| `maxConcurrent` | `1` | live | Lock slots. Match your server's parallel decode slots |
| `lockWaitSec` | `7200` | live | How long a `QUEUED` job waits before `FAILED` |
| `braveSearchUrl` | — | per job | MCP-over-HTTP endpoint used by `--brave-search`. Needed by local-deep-research |
| `tiers` | — | per job | Model ranking: ordered substring preferences. See [ranking](ranking-and-grading.md#1-model-ranking-picking-the-model-and-effort) |
| `models` | — | per job | Per-model effort profiles: `efforts`, `defaultEffort`, `reasoningOffEffort` |

## Adding your model

1. Check that the server lists it with tool calling:
   `Invoke-RestMethod http://<host>:<port>/v1/models | ConvertTo-Json -Depth 5`
2. Add a substring of its id to the front of a tier:
   `"default": ["my-model-id", ...]`
3. Probe which effort levels its chat template accepts. Send a tiny `/v1/messages` request with
   `"output_config": {"effort": "<level>"}` for each of `low`, `medium`, `high` and `xhigh`, and
   add a `models` profile with the ones that return 200. If you skip the profile, the script sends
   `medium` without validation.
4. Dry-run the resolver:
   `python "$HOME/.claude/skills/delegate-local/scripts/local_model.py" --tier default`

## Server-side settings that matter

- **Sampling is server-side only.** Claude Code sends no `temperature` / `top_p` / `top_k` over
  the Anthropic API. Set them in your server's model config, from the model card.
- **Context length.** On a basic roster, llama-swap reports `context_length`. The script passes it
  through so the CLI budgets compaction against the real window instead of 200k.
- **Parallel slots.** `maxConcurrent` only limits the client side. The server must actually run
  that many slots (`llama-server -np N`), or jobs still queue inside it.

## Environment variables

| Variable | Effect |
| :-- | :-- |
| `DELEGATE_BASE_URL` | Overrides `baseUrl` |
| `DELEGATE_EFFORT` | Default effort when `--effort` is not given (still validated) |
