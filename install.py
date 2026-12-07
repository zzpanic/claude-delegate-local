"""Install the delegate-local (and optionally local-deep-research) skills into Claude Code.

Copies skills/<name> into ~/.claude/skills/<name> and creates ~/.claude-delegate/config.json from
config/config.example.json if it does not exist yet. Never overwrites an existing config. An
existing skill folder is left alone unless --force is given, in which case it is renamed to
<name>.bak-<timestamp> first (nothing is deleted).

  python install.py                          both skills
  python install.py --skills delegate-local  just the core skill
  python install.py --force                  upgrade, backing up the old copies
"""

from __future__ import annotations

import argparse
import datetime
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent
SKILLS = ("delegate-local", "local-deep-research")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--skills", nargs="+", choices=SKILLS, default=list(SKILLS))
    ap.add_argument("--skills-dir", type=Path, default=Path.home() / ".claude" / "skills")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)

    if ("local-deep-research" in a.skills and "delegate-local" not in a.skills
            and not (a.skills_dir / "delegate-local").exists()):
        print("error: local-deep-research runs on top of delegate-local. Install delegate-local too.")
        return 2
    if sys.version_info < (3, 9):
        print(f"warning: Python 3.9+ is required; this is {sys.version.split()[0]}.")
    for tool in ("claude", "git"):
        if not shutil.which(tool):
            print(f"warning: '{tool}' not found on PATH.")

    a.skills_dir.mkdir(parents=True, exist_ok=True)
    for name in a.skills:
        src, dst = REPO / "skills" / name, a.skills_dir / name
        if dst.exists():
            if not a.force:
                print(f"warning: {dst} already exists; skipped. Re-run with --force to back it up and replace it.")
                continue
            bak = dst.with_name(f"{name}.bak-{datetime.datetime.now():%Y%m%d-%H%M%S}")
            dst.rename(bak)
            print(f"Backed up existing {name} to {bak}")
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        print(f"Installed {name} -> {dst}")

    # Outside ~/.claude on purpose: Claude Code denies writes under it.
    root = Path.home() / ".claude-delegate"
    for sub in ("jobs", "grades"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    cfg = root / "config.json"
    if cfg.exists():
        print(f"Kept existing {cfg}")
    else:
        shutil.copyfile(REPO / "config" / "config.example.json", cfg)
        print(f"Created {cfg} -- edit baseUrl, tiers and models for your server.")

    scripts = a.skills_dir / "delegate-local" / "scripts"
    print(f"""
Next:
  1. Edit {cfg} (baseUrl, tiers, models, maxConcurrent; braveSearchUrl for local-deep-research).
  2. Check model ranking:  python "{scripts / 'local_model.py'}" --tier default
  3. Smoke test:           see README.md -> "Verify the install".""")
    return 0


if __name__ == "__main__":
    sys.exit(main())
