#!/usr/bin/env python3
"""Lint local-deep-research frontmatter against the schema — catches the drift that
silently breaks Dataview queries and dead-ends citation click-throughs.

Checks, for every markdown file it's given:
  - a parseable YAML frontmatter block with `type` in {source, topic-summary, plan, report};
  - the block is valid under STRICT YAML quoting rules (invalid escapes in
    double-quoted strings, lone quotes, unquoted ': ') -- a block a strict
    parser rejects makes Obsidian drop every property of the note, silently
    (added 2026-11-18); PyYAML cross-checks when installed;
  - all core fields for that type present and non-empty;
  - enum fields restricted to their exact allowed values (case-sensitive);
  - fields declared as lists are real YAML lists, not comma-separated scalars;
  - date fields are real YYYY-MM-DD dates;
  - source filenames match YYYYMMDD-slug.md, and the leading 8 digits equal
    the `retrieved` field reformatted with no dashes;
  - a source's `topic:` field equals its parent topic folder's name;
  - every relative markdown link in the body of summary.md / REPORT.md
    resolves to a file that actually exists on disk (the mechanical half of
    the click-through-citation requirement).

No external dependency: frontmatter is parsed by hand (line-based). Exits non-zero
with an itemized per-file error list on any violation, so it can gate a batch
programmatically as well as being human-readable.

Usage:
    python validate_frontmatter.py "research/some-query-20260802"        # full tree
    python validate_frontmatter.py "research/some-query-20260802/topics/some-topic"  # one topic
"""
import argparse
import glob
import os
import re
import sys

ENUM_FIELDS = {
    "answers_topic": {"full", "partial", "none"},
    "source_type": {"primary", "secondary", "aggregator"},
    "status": {"complete", "partial", "insufficient"},  # topic-summary
    "confidence": {"high", "medium", "low"},             # report
}
# plan.status uses a different allowed set than topic-summary.status; handled specially below.
PLAN_STATUS = {"draft", "confirmed"}

LIST_FIELDS = {
    "keywords", "related_topics", "topics", "top_keywords", "gaps", "topics_partial",
}
NUMBER_FIELDS = {"relevance_score", "corroboration_score", "avg_relevance_score"}
INT_FIELDS = {"source_count", "topic_count", "search_iterations"}
DATE_FIELDS = {"retrieved", "published", "created", "date"}

SCHEMA = {
    "source": {
        "core": ["type", "url", "site", "title", "retrieved", "topic", "keywords",
                 "relevance_score", "answers_topic", "related_topics"],
        "extended": ["corroboration_score", "published", "author", "source_type"],
    },
    "topic-summary": {
        "core": ["type", "topic", "topic_name", "status", "source_count", "created"],
        "extended": ["top_keywords", "avg_relevance_score", "search_iterations", "gaps"],
    },
    "plan": {
        "core": ["type", "query", "date", "topics"],
        "extended": ["topic_count", "status", "notes"],
    },
    "report": {
        "core": ["type", "query", "date", "topics"],
        "extended": ["confidence", "topics_partial", "source_count"],
    },
}

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
NUM_RE = re.compile(r"^-?\d+(\.\d+)?$")
LINK_RE = re.compile(r"\[[^\]]*\]\(([^)]+)\)")


# ---------------------------------------------------------------------------
# Frontmatter parsing (line-based, no external dependency)
# ---------------------------------------------------------------------------

def read_frontmatter_block(path):
    text = open(path, encoding="utf-8").read()
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?", text, re.S)
    if not m:
        return None, text
    return m.group(1).splitlines(), text[m.end():]


def unquote(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1]
    return v


def parse_inline_list(v):
    inner = v.strip()[1:-1].strip()
    if not inner:
        return []
    return [unquote(item.strip()) for item in inner.split(",")]


def parse_frontmatter(lines):
    """Returns dict: key -> str (scalar) or list[str] (list)."""
    fm = {}
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*)$", line)
        if not m:
            i += 1
            continue
        key, rest = m.group(1), m.group(2).rstrip()
        if rest.startswith("[") and rest.endswith("]"):
            fm[key] = parse_inline_list(rest)
            i += 1
        elif rest == "":
            # possible block list on following indented lines
            items = []
            j = i + 1
            while j < n and re.match(r"^\s+-\s*(.+)$", lines[j]):
                items.append(unquote(re.match(r"^\s+-\s*(.+)$", lines[j]).group(1)))
                j += 1
            if items:
                fm[key] = items
                i = j
            else:
                fm[key] = ""
                i += 1
        else:
            fm[key] = unquote(rest)
            i += 1
    return fm


# ---------------------------------------------------------------------------
# YAML syntax check (added 2026-11-18, Obsidian vault incident)
#
# The hand parser above is lenient: it accepts frontmatter that a strict YAML
# parser (Obsidian, Dataview, Bases) rejects. When that happens the WHOLE block
# is dropped -- the note has no properties and silently disappears from every
# query, while this gate still reported it clean. These checks enforce the
# quoting rules that cause it, stdlib-only; PyYAML, if installed, cross-checks.
# ---------------------------------------------------------------------------

YAML_ESCAPES = set('0abt\tnvfre "/\\N_LPxuU')
YAML_WHY = ("strict YAML parsers (Obsidian, Dataview, Bases) reject the whole "
            "frontmatter, so the note has NO properties and drops out of every query")
YAML_KEY_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_.-]*)\s*:(?:\s+(.*))?$")


def split_inline_list(inner):
    """Split the inside of [a, "b, c", 'd'] on commas outside quotes."""
    items, buf, q, k = [], "", None, 0
    while k < len(inner):
        c = inner[k]
        if q == '"' and c == "\\" and k + 1 < len(inner):
            buf += inner[k:k + 2]
            k += 2
            continue
        if q == "'" and c == "'" and inner[k + 1:k + 2] == "'":
            buf += "''"
            k += 2
            continue
        if q is None and c in "\"'" and not buf.strip():
            q = c
        elif q is not None and c == q:
            q = None
        elif q is None and c == ",":
            items.append(buf.strip())
            buf = ""
            k += 1
            continue
        buf += c
        k += 1
    if buf.strip():
        items.append(buf.strip())
    return items


def _quoted_end(s):
    """s starts with a quote: return (index of the closing quote, error-or-None)."""
    q, k = s[0], 1
    while k < len(s):
        c = s[k]
        if q == '"' and c == "\\":
            nxt = s[k + 1:k + 2]
            if nxt not in YAML_ESCAPES:
                return -1, (f"invalid YAML escape '\\{nxt}' in a double-quoted string -- "
                            f"{YAML_WHY}. Fix: put strings containing backslashes "
                            f"(Windows paths) in single quotes, doubling any inner ' as '', "
                            f"or write '\\\\'")
            k += 2
            continue
        if c == q:
            if q == "'" and s[k + 1:k + 2] == "'":
                k += 2
                continue
            return k, None
        k += 1
    return -1, (f"quoted string is not closed on the same line -- {YAML_WHY}. "
                f"Fix: close the quote; keep frontmatter strings on one line")


def check_yaml_scalar(s, where, in_list=False):
    s = s.strip()
    if not s or s[0] in "|>{&*!":
        return []  # block scalar / flow map / anchor / alias / tag: left to PyYAML
    if s[0] in "\"'":
        end, err = _quoted_end(s)
        if err:
            return [f"{where}: {err}"]
        rest = s[end + 1:].strip()
        if rest.startswith(":"):  # a quoted key: check its value
            return check_yaml_scalar(rest[1:], where)
        if rest and not rest.startswith("#"):
            return [f"{where}: text after the closing quote ({rest[:30]!r}) -- {YAML_WHY}. "
                    f"Fix: put the whole value inside the quotes"]
        return []
    if s[0] == "[":
        m = re.match(r"^\[(.*)\]\s*(#.*)?$", s)
        if not m:
            return []  # multi-line flow list: left to PyYAML
        errs = []
        for item in split_inline_list(m.group(1)):
            errs += check_yaml_scalar(item, where + " list item", in_list=True)
        return errs
    if s[0] in "@`":
        return [f"{where}: plain value starts with reserved character '{s[0]}' -- "
                f"{YAML_WHY}. Fix: quote the value"]
    plain = re.split(r"\s#", s, maxsplit=1)[0].rstrip()  # drop a trailing comment
    if ": " in plain or plain.endswith(":"):
        if in_list:
            return [f"{where}: unquoted item contains ': ', so YAML reads it as a one-entry "
                    f"key/value map, not a string (the field silently changes type). "
                    f"Fix: quote the item"]
        return [f"{where}: unquoted value contains ': ' (YAML reads it as a nested key) -- "
                f"{YAML_WHY}. Fix: quote the value, e.g. key: 'a: b'"]
    return []


def check_yaml_syntax(lines):
    """Stdlib check of the quoting rules a strict YAML parser enforces;
    PyYAML cross-checks when installed. Returns a list of error strings."""
    errs, block_col = [], None
    for idx, raw in enumerate(lines, start=2):  # line 1 is the opening ---
        line = raw.rstrip()
        if not line.strip():
            continue
        col = len(line) - len(line.lstrip())
        if block_col is not None:
            if col > block_col:
                continue  # inside a | or > block scalar
            block_col = None
        content = line.strip()
        if content.startswith("#"):
            continue
        in_list = False
        while content == "-" or content.startswith("- "):
            in_list = True
            content = content[1:].lstrip()
        col = len(line) - len(content)
        if not content:
            continue
        m = YAML_KEY_RE.match(content)
        if m:
            key, val = m.group(1), (m.group(2) or "").strip()
            if val[:1] in ("|", ">"):
                block_col = col
                continue
            errs += check_yaml_scalar(val, f"frontmatter line {idx} ('{key}')")
        else:
            where = f"frontmatter line {idx}" + (" (list item)" if in_list else "")
            errs += check_yaml_scalar(content, where, in_list=in_list)
    if not errs:
        try:
            import yaml
        except ImportError:
            return errs
        try:
            yaml.safe_load("\n".join(lines))
        except yaml.YAMLError as e:
            msg = " ".join(str(e).split())[:200]
            errs.append(f"strict YAML parse failed (PyYAML cross-check): {msg} -- {YAML_WHY}")
    return errs


def load(path):
    lines, body = read_frontmatter_block(path)
    if lines is None:
        return None, body
    return parse_frontmatter(lines), body


# ---------------------------------------------------------------------------
# Field-level checks
# ---------------------------------------------------------------------------

ALLOW_EMPTY_LIST = {"related_topics", "gaps", "topics_partial"}


def check_fields(fm, ftype, path):
    errs = []
    schema = SCHEMA[ftype]
    for key in schema["core"]:
        if key not in fm or fm[key] in ("", None):
            errs.append(f"missing required field '{key}'")
        elif fm[key] == [] and key not in ALLOW_EMPTY_LIST:
            errs.append(f"field '{key}' is an empty list but must have at least one item")

    for key in LIST_FIELDS & set(fm):
        if not isinstance(fm[key], list):
            errs.append(f"field '{key}' should be a YAML list, got a scalar "
                        f"({fm[key]!r} — comma-separated strings aren't parsed as lists)")

    for key in NUMBER_FIELDS & set(fm):
        v = fm[key]
        if isinstance(v, list) or not NUM_RE.match(str(v)):
            errs.append(f"field '{key}' should be a number, got {v!r}")

    for key in INT_FIELDS & set(fm):
        v = fm[key]
        if isinstance(v, list) or not re.match(r"^\d+$", str(v)):
            errs.append(f"field '{key}' should be a non-negative integer, got {v!r}")

    for key in DATE_FIELDS & set(fm):
        v = fm[key]
        if isinstance(v, list) or (v not in ("", None) and not DATE_RE.match(str(v))):
            errs.append(f"field '{key}' should be a YYYY-MM-DD date, got {v!r}")

    for key, allowed in ENUM_FIELDS.items():
        if key not in fm or fm[key] in ("", None):
            continue
        if key == "status" and ftype == "plan":
            allowed = PLAN_STATUS
        if isinstance(fm[key], list) or fm[key] not in allowed:
            errs.append(f"field '{key}' = {fm[key]!r} not in {sorted(allowed)}")

    return errs


def check_source_filename(path, fm):
    errs = []
    fname = os.path.basename(path)
    m = re.match(r"^(\d{8})-([a-z0-9-]+)\.md$", fname)
    if not m:
        errs.append(f"filename '{fname}' does not match YYYYMMDD-slug.md")
        return errs
    fname_date, retrieved = m.group(1), fm.get("retrieved")
    if retrieved and DATE_RE.match(str(retrieved)):
        expected = str(retrieved).replace("-", "")
        if fname_date != expected:
            errs.append(f"filename date {fname_date} does not match retrieved={retrieved} "
                        f"(expected {expected})")
    return errs


def check_source_topic_consistency(path, fm):
    # path = .../topics/<topic-slug>/sources/<file>.md
    topic_dir = os.path.basename(os.path.dirname(os.path.dirname(path)))
    fm_topic = fm.get("topic")
    if fm_topic and fm_topic != topic_dir:
        return [f"topic field '{fm_topic}' does not match parent folder '{topic_dir}'"]
    return []


def check_source_url_linked(fm, body):
    # The whole point of filing a source is a clickable trail down to the original page --
    # a bare URL string (even if some viewers auto-link it) doesn't satisfy that; it must be a
    # real markdown link, and it must actually point at this file's own `url` field.
    url = fm.get("url")
    if not url or isinstance(url, list):
        return []
    linked_targets = {t.split(" ")[0].strip() for t in LINK_RE.findall(body)}
    if url not in linked_targets:
        return [f"body has no markdown link '[...]({url})' to this source's own url -- "
                f"a bare URL string doesn't count, it must be inside [...](...)"]
    return []


def check_links(path, body):
    errs = []
    base_dir = os.path.dirname(path)
    for target in LINK_RE.findall(body):
        target = target.split(" ")[0].strip()  # drop optional "title" part of md link
        if target.startswith(("http://", "https://", "mailto:", "#")):
            continue
        resolved = os.path.normpath(os.path.join(base_dir, target))
        if not os.path.isfile(resolved):
            errs.append(f"broken relative link '{target}' -> {resolved} does not exist")
    return errs


# ---------------------------------------------------------------------------
# File-type validators
# ---------------------------------------------------------------------------

def validate_file(path, expected_type, check_body_links=False):
    fm, body = load(path)
    if fm is None:
        return [f"{path}: ERROR no YAML frontmatter block"]

    errs = check_yaml_syntax(read_frontmatter_block(path)[0])
    actual_type = fm.get("type")
    if actual_type != expected_type:
        errs.append(f"expected type '{expected_type}', got {actual_type!r}")
        ftype = actual_type if actual_type in SCHEMA else expected_type
    else:
        ftype = expected_type

    errs += check_fields(fm, ftype, path)

    if ftype == "source":
        errs += check_source_filename(path, fm)
        errs += check_source_topic_consistency(path, fm)
        errs += check_source_url_linked(fm, body)

    if check_body_links:
        errs += check_links(path, body)

    return [f"{path}: {e}" for e in errs]


def classify_root(path):
    if os.path.isdir(os.path.join(path, "topics")):
        return "full"
    if os.path.isdir(os.path.join(path, "sources")) or os.path.isfile(os.path.join(path, "summary.md")):
        return "topic"
    return None


def validate_topic_folder(topic_dir):
    all_errs = []
    summary = os.path.join(topic_dir, "summary.md")
    status = None
    if os.path.isfile(summary):
        all_errs += validate_file(summary, "topic-summary", check_body_links=True)
        fm, _ = load(summary)
        status = fm.get("status") if fm else None
    else:
        all_errs.append(f"{topic_dir}: missing summary.md")

    sources = sorted(glob.glob(os.path.join(topic_dir, "sources", "*.md")))
    # A topic that came back "insufficient" may legitimately have zero filed
    # sources — that's what insufficient means. complete/partial must have filed
    # at least one, since that's the whole basis for calling it either of those.
    if not sources and status != "insufficient":
        all_errs.append(f"{topic_dir}: no filed sources under sources/ (status={status!r})")
    for src in sources:
        all_errs += validate_file(src, "source")
    return all_errs, len(sources)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path", help="research/<slug>-<date>/ root, or a single topics/<slug>/ folder")
    args = ap.parse_args()
    root = os.path.abspath(args.path)

    scope = classify_root(root)
    if scope is None:
        sys.exit(f"'{root}' is neither a research root (has topics/) nor a topic folder "
                 f"(has sources/ or summary.md)")

    all_errs = []
    total_sources = 0

    if scope == "full":
        plan = os.path.join(root, "PLAN.md")
        report = os.path.join(root, "REPORT.md")
        if os.path.isfile(plan):
            all_errs += validate_file(plan, "plan")
        else:
            all_errs.append(f"{plan}: missing")
        if os.path.isfile(report):
            all_errs += validate_file(report, "report", check_body_links=True)
        else:
            all_errs.append(f"{report}: missing")

        topic_dirs = sorted(d for d in glob.glob(os.path.join(root, "topics", "*")) if os.path.isdir(d))
        if not topic_dirs:
            all_errs.append(f"{root}: no topic folders under topics/")
        for td in topic_dirs:
            errs, n = validate_topic_folder(td)
            all_errs += errs
            total_sources += n
        print(f"scope: full tree ({len(topic_dirs)} topics, {total_sources} sources)")
    else:
        all_errs, total_sources = validate_topic_folder(root)
        print(f"scope: topic folder ({total_sources} sources)")

    if all_errs:
        for e in all_errs:
            print(f"  - {e}")
        print(f"\nFAIL: {len(all_errs)} issue(s) found.")
        sys.exit(1)
    print("OK: all frontmatter valid.")


if __name__ == "__main__":
    main()
