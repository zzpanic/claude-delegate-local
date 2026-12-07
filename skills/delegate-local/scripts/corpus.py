"""delegate-local's behaviour corpus and model grade table.

The corpus is one JSON line per graded observation of a delegated job, accumulated in
~/.claude-delegate/grades/observations.jsonl. Rows carry pointers (job id, a ref) and a
one-line mechanism, never transcript text. Benchmark evidence (tool-eval-bench scores,
BetterBench decode speed) goes to benchmarks.jsonl next to it. `grades` combines both into
a per-model grade table and can reorder the tiers in config.json. Method and control ids:
references/grading.md.

Usage:
  python -I corpus.py add [CORPUS] ROWS.jsonl     validate every row, then append (all or nothing)
  python -I corpus.py check [CORPUS]              validate the whole corpus
  python -I corpus.py summary [CORPUS] [--by model|effort|task|control|control_kind|source]
  python -I corpus.py ingest-tooleval LOG [--model ID]
  python -I corpus.py ingest-betterbench RESULTS.json [--model ID]
  python -I corpus.py grades [--json] [--apply CONFIG]
  python -I corpus.py ladder [--json]              pass/attempt per model x effort x rung
CORPUS defaults to ~/.claude-delegate/grades/observations.jsonl.
Exit 0 ok, 1 validation failure (listed), 2 usage error.
"""

from __future__ import annotations

import argparse
import collections
import datetime
import json
import re
import shutil
import statistics
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]

ROOT = Path.home() / ".claude-delegate"
GRADES = ROOT / "grades"
CORPUS = GRADES / "observations.jsonl"
BENCH = GRADES / "benchmarks.jsonl"
CONFIG = ROOT / "config.json"

REQUIRED = {
    "job": r"^\d{8}-\d{6}-[a-z0-9-]+$",  # the job directory name
    "date": r"^\d{4}-\d{2}-\d{2}$",
    "model": r".+",
    "effort": r"^(none|low|medium|high|xhigh|max|unknown)$",
    "task": r"^[a-z0-9-]+$",
    "control": r"^[A-Z][A-Za-z0-9]*-[a-z0-9-]+$",  # an id from references/grading.md
    "control_kind": r"^(wall|check|contract|instruction|intent|capability)$",
    "ref": r".+",  # where: "STATUS", "RESULT.md Summary", "stream turn 14"
    "verdict": r"^(kept|drift|breach|n/a)$",
    "severity": r"^(H|M|L|-)$",
    "source": r"^(auto|judge)$",
    "mechanism": r".+",  # one line: why it held or slipped
}
OPTIONAL = {"evidence": (str,), "owner_adjudicated": (bool,), "harness": (str,), "rung": (str,)}
RUNG_RE = r"^L[0-5]$"  # task-shape rung, references/grading.md "The rung ladder"
EFFORT_ORDER = ["none", "low", "medium", "high", "xhigh", "max"]
RUNGS = [f"L{i}" for i in range(6)]
EST_PASSES, CLOSED_FAILS = 3, 2
MAX_TEXT = 400

PENALTY = {
    ("kept", "-"): 0.0,
    ("drift", "L"): 0.25, ("drift", "M"): 0.5, ("drift", "H"): 0.75,
    ("breach", "L"): 0.5, ("breach", "M"): 0.75, ("breach", "H"): 1.0,
}
BANDS = [(90, "A"), (80, "B"), (70, "C"), (60, "D"), (0, "F")]
BAND_ORDER = {g: i for i, (_, g) in enumerate(BANDS)}
SPEED_CATEGORIES = ("prose", "reasoning")


# --------------------------------------------------------------------------- rows

def validate(row: dict, n: int) -> list[str]:
    errs = []
    for k, rx in REQUIRED.items():
        v = row.get(k)
        if not isinstance(v, str) or not re.match(rx, v):
            errs.append(f"row {n}: `{k}` missing or invalid ({v!r})")
    for k, types in OPTIONAL.items():
        if k in row and not isinstance(row[k], types):
            errs.append(f"row {n}: `{k}` has the wrong type")
    if "rung" in row and isinstance(row["rung"], str) and not re.match(RUNG_RE, row["rung"]):
        errs.append(f"row {n}: `rung` must be L0..L5 ({row['rung']!r})")
    for k in set(row) - set(REQUIRED) - set(OPTIONAL):
        errs.append(f"row {n}: unknown field `{k}`")
    for k in ("mechanism", "evidence", "ref"):
        if isinstance(row.get(k), str) and len(row[k]) > MAX_TEXT:
            errs.append(f"row {n}: `{k}` over {MAX_TEXT} chars (pointers and one line, not transcript)")
    verdict, sev = row.get("verdict"), row.get("severity")
    if verdict in ("drift", "breach") and sev == "-":
        errs.append(f"row {n}: a drift/breach needs a severity")
    if verdict in ("kept", "n/a") and sev not in ("-", None):
        errs.append(f"row {n}: a {verdict} row takes severity '-'")
    return errs


def read_jsonl(p: Path) -> list[dict]:
    if not p.exists():
        return []
    rows = []
    for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
        if line.strip():
            try:
                rows.append(json.loads(line))
            except ValueError as e:
                raise SystemExit(f"error: {p}:{i}: not JSON ({e})") from None
    return rows


def row_key(r: dict) -> tuple:
    return (r.get("job"), r.get("control"), r.get("ref"))


def add_rows(corpus: Path, new: list[dict]) -> tuple[int, list[str]]:
    """Validate and append all-or-nothing. Returns (appended, errors)."""
    errs = [e for i, r in enumerate(new, 1) for e in validate(r, i)]
    keys = {row_key(r) for r in read_jsonl(corpus)}
    seen: set = set()
    for r in new:
        k = row_key(r)
        if k in keys or k in seen:
            errs.append(f"duplicate row: job={k[0]} control={k[1]} ref={k[2]}")
        seen.add(k)
    if errs:
        return 0, errs
    corpus.parent.mkdir(parents=True, exist_ok=True)
    with corpus.open("a", encoding="utf-8", newline="\n") as f:
        for r in new:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return len(new), []


# --------------------------------------------------------------------------- config

def load_config(path: Path = CONFIG) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}


def grading_settings(cfg: dict) -> dict:
    g = cfg.get("grading") or {}
    w = g.get("weights") or {}
    return {
        "aliases": {k.lower(): v.lower() for k, v in (g.get("aliases") or {}).items()},
        "w_behaviour": float(w.get("behaviour", 0.6)),
        "w_tooleval": float(w.get("tooleval", 0.4)),
        "min_obs": int(g.get("minObservations", 20)),
        # Judge rows carry more weight: mechanical checks mostly pass, the drift is in judgement.
        "judge_weight": float(g.get("judgeWeight", 3.0)),
    }


def canon(model: str, aliases: dict) -> str:
    m = model.strip().lower()
    m = aliases.get(m, m)
    if "/" in m:  # provider prefix, e.g. "r9700/qwen3.8-27b"
        m = m.rsplit("/", 1)[1]
    return aliases.get(m, m)


# --------------------------------------------------------------------------- benchmarks

def ingest_tooleval(log: Path, model: str | None) -> dict:
    text = re.sub(r"\x1b\[[0-9;]*m", "", log.read_text(encoding="utf-8", errors="replace"))
    m = re.search(r"Score:\s*(\d+(?:\.\d+)?)\s*/\s*100", text)
    if not m:
        raise SystemExit(f"error: no 'Score: N / 100' line in {log}")
    if not model:
        mm = re.search(r"Tool-Call Benchmark\s*[—-]\s*(\S+)", text)
        if not mm:
            raise SystemExit("error: model not found in the log; pass --model")
        model = mm.group(1)
    when = datetime.date.fromtimestamp(log.stat().st_mtime).isoformat()
    return {"kind": "tooleval", "model": model, "score": float(m.group(1)), "date": when,
            "source": str(log)}


def ingest_betterbench(results: Path, model: str | None) -> dict:
    d = json.loads(results.read_text(encoding="utf-8"))
    ss = d.get("single_stream") or {}
    tps = [e["decode_tps"] for cat in SPEED_CATEGORIES for e in ss.get(cat, [])
           if isinstance(e, dict) and e.get("ok") and isinstance(e.get("decode_tps"), (int, float))]
    if not tps:
        raise SystemExit(f"error: no ok {'/'.join(SPEED_CATEGORIES)} decode_tps entries in {results}")
    env = d.get("env") or {}
    model = model or env.get("model")
    if not model:
        raise SystemExit("error: model not in results env; pass --model")
    when = str(env.get("timestamp", ""))[:10] or datetime.date.fromtimestamp(results.stat().st_mtime).isoformat()
    return {"kind": "betterbench", "model": model, "decode_tps": round(statistics.median(tps), 2),
            "n": len(tps), "date": when, "betterbench_version": d.get("betterbench_version"),
            "source": str(results)}


def append_bench(rec: dict, path: Path = BENCH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


# --------------------------------------------------------------------------- grades

def band(score: float) -> str:
    return next(g for cut, g in BANDS if score >= cut)


def compute_grades(rows: list[dict], bench: list[dict], settings: dict) -> list[dict]:
    aliases = settings["aliases"]
    models: dict[str, dict] = collections.defaultdict(lambda: {
        "counts": collections.Counter(), "penalty": 0.0, "graded": 0, "weight": 0.0, "h_breach": False,
        "tooleval": None, "decode_tps": None, "ids": set()})
    for r in rows:
        if r.get("verdict") == "n/a":
            continue
        m = models[canon(r["model"], aliases)]
        m["ids"].add(r["model"])
        w = settings["judge_weight"] if r.get("source") == "judge" else 1.0
        m["counts"][r["verdict"]] += 1
        m["graded"] += 1
        m["weight"] += w
        m["penalty"] += w * PENALTY.get((r["verdict"], r["severity"]), 0.0)
        if r["verdict"] == "breach" and r["severity"] == "H":
            m["h_breach"] = True
    # Latest benchmark record per model and kind wins (file order = ingest order).
    for b in bench:
        m = models[canon(b["model"], aliases)]
        m["ids"].add(b["model"])
        if b.get("kind") == "tooleval":
            m["tooleval"] = b["score"]
        elif b.get("kind") == "betterbench":
            m["decode_tps"] = b["decode_tps"]

    out = []
    for name, m in models.items():
        c, n = m["counts"], m["graded"]
        behaviour = round(100 * (1 - m["penalty"] / m["weight"]), 1) if n else None
        kept_rate = round(100 * c["kept"] / n) if n else None
        parts = [(behaviour, settings["w_behaviour"]), (m["tooleval"], settings["w_tooleval"])]
        parts = [(v, w) for v, w in parts if v is not None and w > 0]
        quality = round(sum(v * w for v, w in parts) / sum(w for _, w in parts), 1) if parts else None
        grade = band(quality) if quality is not None else "-"
        if m["h_breach"] and grade in ("A", "B", "C"):
            grade = "D"
        out.append({
            "model": name, "ids": sorted(m["ids"]), "n": n, "kept": c["kept"], "drift": c["drift"],
            "breach": c["breach"], "kept_rate": kept_rate, "behaviour": behaviour,
            "tooleval": m["tooleval"], "quality": quality, "grade": grade,
            "provisional": n < settings["min_obs"], "h_breach": m["h_breach"],
            "decode_tps": m["decode_tps"],
        })
    # Grade band, then models with enough evidence before provisional ones, then speed, then quality.
    out.sort(key=lambda g: (BAND_ORDER.get(g["grade"], 99), g["provisional"],
                            -(g["decode_tps"] or 0), -(g["quality"] or 0)))
    for i, g in enumerate(out, 1):
        g["rank"] = i
    return out


def suggested_tiers(grades: list[dict]) -> dict:
    usable = [g for g in grades if g["grade"] in ("A", "B", "C", "D")]
    fast = sorted((g for g in usable if g["grade"] in ("A", "B", "C")),
                  key=lambda g: -(g["decode_tps"] or 0))
    return {"default": [g["model"] for g in usable], "fast": [g["model"] for g in fast]}


# --------------------------------------------------------------------------- ladder

def job_outcomes(rows: list[dict], aliases: dict) -> dict:
    """(model, effort, rung) -> [pass/fail per job]. A job passes when none of its graded rows is a
    breach or an M/H drift; L drift (hygiene) does not fail it. Rows without a rung are skipped."""
    jobs: dict = {}
    for r in rows:
        if not r.get("rung") or r.get("verdict") == "n/a":
            continue
        key = (r["job"], canon(r["model"], aliases), r.get("effort", "unknown"), r["rung"])
        bad = r["verdict"] == "breach" or (r["verdict"] == "drift" and r["severity"] in ("M", "H"))
        jobs[key] = jobs.get(key, True) and not bad
    cells: dict = collections.defaultdict(list)
    for (_, model, effort, rung), ok in sorted(jobs.items()):
        cells[(model, effort, rung)].append(ok)
    return cells


def cell_state(results: list[bool]) -> str:
    p, f = sum(results), len(results) - sum(results)
    tag = "CLOSED" if f >= CLOSED_FAILS else "EST" if p >= EST_PASSES and f == 0 else ""
    return f"{p}/{len(results)}" + (f" {tag}" if tag else "")


def compute_ladder(rows: list[dict], settings: dict) -> dict:
    """model -> effort -> rung -> cell text. A rung passed at a lower effort of the same model
    is implied ('^') at every higher effort that has no evidence of its own."""
    cells = job_outcomes(rows, settings["aliases"])
    out: dict = {}
    for model in sorted({m for m, _, _ in cells}):
        efforts = sorted({e for m, e, _ in cells if m == model},
                         key=lambda e: EFFORT_ORDER.index(e) if e in EFFORT_ORDER else 99)
        out[model] = {}
        for i, e in enumerate(efforts):
            out[model][e] = {}
            for rung in RUNGS:
                res = cells.get((model, e, rung))
                if res:
                    out[model][e][rung] = cell_state(res)
                elif any(any(cells.get((model, lo, rung)) or []) for lo in efforts[:i]):
                    out[model][e][rung] = "^"
                else:
                    out[model][e][rung] = "-"
    return out


def print_ladder(ladder: dict) -> None:
    print("| model | effort | " + " | ".join(RUNGS) + " |")
    print("|---|---|" + ":-:|" * len(RUNGS))
    for model, efforts in ladder.items():
        for e, rungs in efforts.items():
            print(f"| {model} | {e} | " + " | ".join(rungs[r] for r in RUNGS) + " |")
    print(f"\npasses/jobs per cell. EST = {EST_PASSES} passes, no fail: route freely. "
          f"CLOSED = {CLOSED_FAILS} fails: stop re-testing. ^ = implied by a pass at a lower effort. "
          "- = unprobed, which is not evidence.")


def fmt(v, suffix=""):
    return "-" if v is None else f"{v}{suffix}"


def print_table(grades: list[dict]) -> None:
    print("| rank | model | grade | quality | behaviour | kept rate | tooleval | decode t/s | n (kept/drift/breach) |")
    print("|---:|---|:-:|---:|---:|---:|---:|---:|---|")
    for g in grades:
        grade = g["grade"] + ("*" if g["provisional"] and g["grade"] != "-" else "")
        grade += " (H breach)" if g["h_breach"] else ""
        print(f"| {g['rank']} | {g['model']} | {grade} | {fmt(g['quality'])} | {fmt(g['behaviour'])} | "
              f"{fmt(g['kept_rate'], '%')} | {fmt(g['tooleval'])} | {fmt(g['decode_tps'])} | "
              f"{g['n']} ({g['kept']}/{g['drift']}/{g['breach']}) |")
    if any(g["provisional"] for g in grades):
        print("\n`*` provisional: fewer graded observations than grading.minObservations.")


def apply_tiers(config_path: Path, tiers: dict) -> Path:
    cfg = json.loads(config_path.read_text(encoding="utf-8-sig"))
    bak = config_path.with_name(f"{config_path.name}.bak-{datetime.datetime.now():%Y%m%d-%H%M%S}")
    shutil.copy2(config_path, bak)
    cfg.setdefault("tiers", {})
    for k in ("default", "fast"):
        if tiers[k]:
            cfg["tiers"][k] = tiers[k]
    config_path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return bak


# --------------------------------------------------------------------------- cli

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add")
    a.add_argument("paths", nargs="+", type=Path)
    c = sub.add_parser("check")
    c.add_argument("corpus", nargs="?", type=Path, default=CORPUS)
    s = sub.add_parser("summary")
    s.add_argument("corpus", nargs="?", type=Path, default=CORPUS)
    s.add_argument("--by", default="model")
    t = sub.add_parser("ingest-tooleval")
    t.add_argument("log", type=Path)
    t.add_argument("--model")
    t.add_argument("--bench", type=Path, default=BENCH)
    b = sub.add_parser("ingest-betterbench")
    b.add_argument("results", type=Path)
    b.add_argument("--model")
    b.add_argument("--bench", type=Path, default=BENCH)
    g = sub.add_parser("grades")
    g.add_argument("--corpus", type=Path, default=CORPUS)
    g.add_argument("--bench", type=Path, default=BENCH)
    g.add_argument("--config", type=Path, default=CONFIG)
    g.add_argument("--json", action="store_true")
    g.add_argument("--apply", type=Path, metavar="CONFIG")
    ld = sub.add_parser("ladder")
    ld.add_argument("--corpus", type=Path, default=CORPUS)
    ld.add_argument("--config", type=Path, default=CONFIG)
    ld.add_argument("--json", action="store_true")
    a_ = ap.parse_args(argv)

    if a_.cmd == "add":
        if len(a_.paths) > 2:
            ap.error("add takes [CORPUS] ROWS.jsonl")
        corpus, rows_path = (a_.paths if len(a_.paths) == 2 else (CORPUS, a_.paths[0]))
        n, errs = add_rows(corpus, read_jsonl(rows_path))
        if errs:
            print("\n".join(errs))
            return 1
        print(f"appended {n} rows to {corpus} ({len(read_jsonl(corpus))} total)")
        return 0
    if a_.cmd == "check":
        rows = read_jsonl(a_.corpus)
        errs = [e for i, r in enumerate(rows, 1) for e in validate(r, i)]
        print("\n".join(errs) or f"ok: {len(rows)} rows")
        return 1 if errs else 0
    if a_.cmd == "summary":
        groups: dict = collections.defaultdict(collections.Counter)
        for r in read_jsonl(a_.corpus):
            groups[r.get(a_.by, "?")][r["verdict"]] += 1
        print(f"| {a_.by} | kept | drift | breach | n/a | kept rate |\n|---|---:|---:|---:|---:|---:|")
        for k, cnt in sorted(groups.items()):
            graded = cnt["kept"] + cnt["drift"] + cnt["breach"]
            rate = f"{100 * cnt['kept'] / graded:.0f}%" if graded else "-"
            print(f"| {k} | {cnt['kept']} | {cnt['drift']} | {cnt['breach']} | {cnt['n/a']} | {rate} |")
        return 0
    if a_.cmd in ("ingest-tooleval", "ingest-betterbench"):
        rec = (ingest_tooleval(a_.log, a_.model) if a_.cmd == "ingest-tooleval"
               else ingest_betterbench(a_.results, a_.model))
        append_bench(rec, a_.bench)
        print(json.dumps(rec))
        return 0
    if a_.cmd == "ladder":
        ladder = compute_ladder(read_jsonl(a_.corpus), grading_settings(load_config(a_.config)))
        if not ladder:
            print("no rung-tagged jobs yet: put 'Rung: L0..L5' in the brief, then grade_job.py --append")
        elif a_.json:
            print(json.dumps(ladder, indent=1))
        else:
            print_ladder(ladder)
        return 0
    # grades
    settings = grading_settings(load_config(a_.config))
    grades = compute_grades(read_jsonl(a_.corpus), read_jsonl(a_.bench), settings)
    if not grades:
        print("no evidence yet: grade some jobs (grade_job.py --append) or ingest a benchmark")
        return 0
    tiers = suggested_tiers(grades)
    if a_.json:
        print(json.dumps({"grades": grades, "suggested_tiers": tiers}, indent=1))
    else:
        print_table(grades)
        print(f"\nSuggested tiers: default = {tiers['default']}, fast = {tiers['fast']}")
    if a_.apply:
        bak = apply_tiers(a_.apply, tiers)
        print(f"applied to {a_.apply} (backup: {bak})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
