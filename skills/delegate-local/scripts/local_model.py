"""Resolve a delegate tier to a live, tool-use-capable model id on the local inference server.

Queries LM Studio's /api/v0/models (rich: state, capabilities, context lengths) and falls back to
the generic /v1/models when that endpoint is absent (e.g. llama-swap).

The tool_use capability filter is load-bearing: handing the Claude Code harness a model without
tool support (nuextract3, embedding models) fails on the first tool call with an opaque error.

Usage:
  python local_model.py [--tier default] [--model ID] [--base-url URL] [--config PATH]
Prints one JSON object: Id, BaseUrl, Tier, State, ContextLength, MaxContext, RosterSource.
Exit 0 ok, 1 resolution error (message on stderr).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

DELEGATE_ROOT = Path.home() / ".claude-delegate"
CONFIG = DELEGATE_ROOT / "config.json"


class ResolveError(Exception):
    pass


def load_config(path: Path) -> dict:
    if not path.is_file():
        raise ResolveError(f"Delegate config not found at {path}. Create it (see the delegate-local skill) "
                           "or pass --base-url explicitly.")
    return json.loads(path.read_text(encoding="utf-8-sig"))


def get_json(url: str, timeout: float):
    with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310 (configured local endpoint)
        return json.loads(r.read().decode("utf-8"))


def endpoint_up(url: str) -> bool:
    try:
        get_json(f"{url}/v1/models", 5)
        return True
    except (OSError, ValueError):
        return False


def resolve_base_url(explicit: str | None, config: dict) -> str:
    for cand in (explicit, os.environ.get("DELEGATE_BASE_URL"), config.get("baseUrl")):
        if cand:
            return cand.rstrip("/")
    fallbacks = config.get("fallbackBaseUrls") or []
    for cand in fallbacks:
        if cand and endpoint_up(cand.rstrip("/")):
            return cand.rstrip("/")
    raise ResolveError(f"No reachable local inference endpoint. Tried: {', '.join(fallbacks)}")


def get_roster(base_url: str) -> tuple[list[dict], bool]:
    """Return (roster, rich). Each entry: id, type, state, max_ctx, loaded_ctx, caps, has_cap_info."""
    # LM Studio's native endpoint carries state / capabilities / context lengths.
    try:
        rich = get_json(f"{base_url}/api/v0/models", 10)
        return [{
            "id": m.get("id"), "type": m.get("type"), "state": m.get("state"),
            "max_ctx": m.get("max_context_length"), "loaded_ctx": m.get("loaded_context_length"),
            "caps": list(m.get("capabilities") or []), "has_cap_info": True,
        } for m in rich.get("data") or []], True
    except (OSError, ValueError, AttributeError):
        pass
    # Generic Anthropic/OpenAI-compatible roster. llama-swap adds context_length,
    # capabilities.function_calling and status.value; read them when present so the harness gets the
    # real context window instead of assuming 200k.
    try:
        basic = get_json(f"{base_url}/v1/models", 10)
    except (OSError, ValueError) as e:
        raise ResolveError(f"Could not read the model roster at {base_url}/v1/models: {e}") from None
    out = []
    for m in basic.get("data") or []:
        caps_obj = m.get("capabilities")
        has_cap = isinstance(caps_obj, dict) and "function_calling" in caps_obj
        status = m.get("status")
        out.append({
            "id": m.get("id"), "type": "llm",
            "state": status.get("value", "unknown") if isinstance(status, dict) else "unknown",
            "max_ctx": m.get("context_length"), "loaded_ctx": m.get("context_length"),
            "caps": ["tool_use"] if has_cap and caps_obj.get("function_calling") else [],
            "has_cap_info": has_cap,
        })
    return out, False


def resolve(tier: str = "default", model: str | None = None, base_url: str | None = None,
            config_path: Path = CONFIG) -> dict:
    config = load_config(config_path)
    url = resolve_base_url(base_url, config)
    roster, rich = get_roster(url)
    if not roster:
        raise ResolveError(f"Endpoint {url} returned an empty model roster.")

    # Only models that can actually drive the harness. On a basic roster, drop only models that
    # explicitly report no function calling: the server gives nothing else to filter on.
    if rich:
        cands = [m for m in roster if m["type"] in ("llm", "vlm") and "tool_use" in m["caps"]]
    else:
        cands = [m for m in roster if not m["has_cap_info"] or "tool_use" in m["caps"]]
    if not cands:
        raise ResolveError(f"No tool_use-capable model on {url}. Full roster: "
                           f"{', '.join(str(m['id']) for m in roster)}")
    usable = ", ".join(str(m["id"]) for m in cands)

    # Model ids match case-insensitively, as they did in the PowerShell resolver.
    if model:
        chosen = next((m for m in cands if str(m["id"]).lower() == model.lower()), None)
        if not chosen:
            on = next((m for m in roster if str(m["id"]).lower() == model.lower()), None)
            if on:
                raise ResolveError(f"Model '{model}' exists on {url} but cannot be used: type={on['type']}, "
                                   f"capabilities=[{','.join(on['caps'])}]. It needs tool_use to run inside "
                                   f"the Claude Code harness. Usable: {usable}")
            raise ResolveError(f"Model '{model}' is not on {url}. Usable: {usable}")
    else:
        tiers = config.get("tiers") or {}
        prefs = tiers.get(tier)
        if not prefs:
            raise ResolveError(f"Tier '{tier}' is not defined in {config_path}. Defined: {', '.join(tiers)}")
        chosen = None
        for pref in prefs:
            matched = [m for m in cands if str(pref).lower() in str(m["id"]).lower()]
            if matched:
                # A cold load costs minutes on a big model, so an already-loaded match wins.
                chosen = sorted(matched, key=lambda m: m["state"] != "loaded")[0]
                break
        if not chosen:
            raise ResolveError(f"Tier '{tier}' matched nothing on {url}. Preferences: {', '.join(prefs)}. "
                               f"Usable models: {usable}. Update {config_path}.")

    return {
        "Id": chosen["id"],
        "BaseUrl": url,
        "Tier": "explicit" if model else tier,
        "State": chosen["state"],
        "ContextLength": chosen["loaded_ctx"] or chosen["max_ctx"],
        "MaxContext": chosen["max_ctx"],
        "RosterSource": "/api/v0/models" if rich else "/v1/models",
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tier", default="default")
    ap.add_argument("--model")
    ap.add_argument("--base-url")
    ap.add_argument("--config", type=Path, default=CONFIG)
    a = ap.parse_args(argv)
    try:
        print(json.dumps(resolve(a.tier, a.model, a.base_url, a.config)))
    except (ResolveError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
