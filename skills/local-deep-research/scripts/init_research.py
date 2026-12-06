#!/usr/bin/env python3
"""Scaffold a local-deep-research workspace. Two subcommands, used in sequence:

  1. Before the confirmation checkpoint, create the research root and a
     valid (but topic-less) PLAN.md stub:

         python init_research.py new "<the user's research question>"

     Prints the created root path (research/<query-slug>-<YYYYMMDD>/) — capture
     it, you'll need it for every later step.

  2. After the user confirms the topic list, lock it in and scaffold each
     topic's folder:

         python init_research.py topics "<root>" "topic-slug-a,topic-slug-b,..."

     Creates topics/<slug>/sources/ for each slug, and rewrites PLAN.md's
     `topics` and `status` fields to match (status becomes "confirmed").

Never clobbers an existing PLAN.md's prose body or an existing topic folder's
contents — only the `topics`/`topic_count`/`status` frontmatter lines are
rewritten, and topic folders are created with exist_ok=True.

No external dependencies.
"""
import argparse
import datetime
import os
import re
import sys

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from slugify import slugify  # noqa: E402


def today_iso():
    return datetime.date.today().isoformat()


def today_compact():
    return datetime.date.today().strftime("%Y%m%d")


def cmd_new(args):
    query_slug = slugify(args.query)
    root = os.path.join("research", f"{query_slug}-{today_compact()}")
    os.makedirs(root, exist_ok=True)

    plan_path = os.path.join(root, "PLAN.md")
    if os.path.exists(plan_path):
        print(f"kept existing {plan_path}")
    else:
        template_path = os.path.join(SKILL_DIR, "assets", "plan-template.md")
        text = open(template_path, encoding="utf-8").read()
        # Escape embedded double-quotes so a query like `the "best" model` stays
        # valid YAML inside a double-quoted scalar rather than breaking the block.
        safe_query = args.query.replace('"', '\\"')
        text = text.replace("__QUERY__", safe_query, 1)
        # Unquoted — a real YAML date, not a string, so Dataview's date
        # functions (sort, dateformat, comparisons) actually work on it.
        text = text.replace("__DATE__", today_iso(), 1)
        with open(plan_path, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"wrote {plan_path}")

    print(f"\nROOT: {os.path.abspath(root)}")
    print("Next: fill in PLAN.md's topic breakdown, confirm scope with the user, "
          "then run: python init_research.py topics \"<root>\" \"slug-a,slug-b,...\"")


def cmd_topics(args):
    root = args.root
    if not os.path.isdir(root):
        sys.exit(f"root '{root}' does not exist — run 'new' first")
    plan_path = os.path.join(root, "PLAN.md")
    if not os.path.isfile(plan_path):
        sys.exit(f"'{plan_path}' missing — run 'new' first")

    slugs = [s.strip() for s in args.topics.split(",") if s.strip()]
    if not slugs:
        sys.exit("no topic slugs given")
    bad = [s for s in slugs if s != slugify(s)]
    if bad:
        sys.exit(f"not valid slugs (must already be slugified): {bad}")

    created = kept = 0
    for slug in slugs:
        sources_dir = os.path.join(root, "topics", slug, "sources")
        if os.path.isdir(sources_dir):
            kept += 1
        else:
            try:
                os.makedirs(sources_dir, exist_ok=True)
            except OSError as e:
                sys.exit(f"could not create '{sources_dir}': {e}\n"
                         f"(on Windows this is often the ~260-char MAX_PATH limit — "
                         f"try running from a shallower working directory, or shorten "
                         f"the query/topic names)")
            created += 1
    print(f"topic folders: {created} created, {kept} already present ({len(slugs)} total)")

    text = open(plan_path, encoding="utf-8").read()
    inline_list = "[" + ", ".join(slugs) + "]"
    text, n_topics = re.subn(r"^topics:.*$", f"topics: {inline_list}", text, count=1, flags=re.M)
    text, n_count = re.subn(r"^topic_count:.*$", f"topic_count: {len(slugs)}", text, count=1, flags=re.M)
    text, n_status = re.subn(r'^status:.*$', 'status: "confirmed"', text, count=1, flags=re.M)
    if not (n_topics and n_count and n_status):
        sys.exit(f"'{plan_path}' frontmatter is missing topics/topic_count/status fields — "
                 f"was it hand-edited away from the template? Fix it manually.")
    with open(plan_path, "w", encoding="utf-8") as f:
        f.write(text)
    print(f"updated {plan_path}: topics={inline_list}, status=confirmed")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_new = sub.add_parser("new", help="create the research root + PLAN.md stub")
    p_new.add_argument("query", help="the user's research question, verbatim")
    p_new.set_defaults(func=cmd_new)

    p_topics = sub.add_parser("topics", help="lock in confirmed topics, scaffold their folders")
    p_topics.add_argument("root", help="research/<slug>-<date>/ path printed by 'new'")
    p_topics.add_argument("topics", help="comma-separated topic slugs, e.g. 'topic-a,topic-b'")
    p_topics.set_defaults(func=cmd_topics)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
