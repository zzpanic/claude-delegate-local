#!/usr/bin/env python3
"""Shared slug logic — the main model, N per-topic worker jobs, and the validator all
need to agree on the same slug for the same string, or folder names, topic:
frontmatter fields, and citation links silently drift apart.

Two uses:
  - Plain slug (topic slugs, query slug for the research root folder name):
        python slugify.py "Some Topic Name"          -> some-topic-name
  - Collision-safe source filename (YYYYMMDD-slug.md), checked against an
    existing directory's contents so two sources with similar titles never
    clobber each other:
        python slugify.py "Some Article Title" --date 20260802 --dir path/to/sources
                                                       -> 20260802-some-article-title.md

Also importable as a library: `from slugify import slugify, source_filename`.

No external dependencies.
"""
import argparse
import os
import re

# Kept short deliberately: query-slug, topic-slug, and source-slug all
# compound into one path (research/<query>-<date>/topics/<topic>/sources/
# <date>-<source>.md), and Windows' legacy MAX_PATH (260 chars) is the
# default on most machines (long-path support is opt-in, not on by default).
# 30 keeps the structural part of that path (from "research/" down) under
# ~140 chars, leaving headroom for whatever working directory it's run from.
MAX_SLUG_LEN = 30


def slugify(text, max_len=MAX_SLUG_LEN):
    s = text.strip().lower()
    s = re.sub(r"[^a-z0-9]+", "-", s)
    s = re.sub(r"-{2,}", "-", s).strip("-")
    if not s:
        s = "untitled"
    if len(s) > max_len:
        s = s[:max_len].rstrip("-")
    return s


def source_filename(title, date_yyyymmdd, sources_dir):
    """Return a collision-safe 'YYYYMMDD-slug.md' filename, not yet created on disk."""
    if not re.match(r"^\d{8}$", date_yyyymmdd):
        raise ValueError(f"date must be YYYYMMDD (8 digits, no dashes), got {date_yyyymmdd!r}")
    base_slug = slugify(title)
    existing = set()
    if os.path.isdir(sources_dir):
        existing = set(os.listdir(sources_dir))

    candidate = f"{date_yyyymmdd}-{base_slug}.md"
    if candidate not in existing:
        return candidate
    n = 2
    while True:
        candidate = f"{date_yyyymmdd}-{base_slug}-{n}.md"
        if candidate not in existing:
            return candidate
        n += 1


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("text", help="title or name to slugify")
    ap.add_argument("--date", help="YYYYMMDD (no dashes) — switches to source-filename mode")
    ap.add_argument("--dir", default=".", help="sources/ directory to check for collisions "
                                                "(source-filename mode only)")
    args = ap.parse_args()

    if args.date:
        print(source_filename(args.text, args.date, args.dir))
    else:
        print(slugify(args.text))


if __name__ == "__main__":
    main()
