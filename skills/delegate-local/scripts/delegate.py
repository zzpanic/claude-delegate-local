"""Run a delegated job on the local model using a nested, isolated Claude Code harness.

Scaffolds a job directory, generates per-job permissions, launches `claude -p` against the local
inference server with a scrubbed environment, and captures the result. Standard library only;
runs the same on Windows, Linux and macOS.

Two write scopes:
  job      (default) the worker may only write inside <job>/out. RESULT.md is the deliverable.
  project  the worker edits real files under --write-path. RESULT.md is a manifest, and a clean
           git tree is required so `git checkout .` is a complete undo.

Usage:
  python delegate.py run --name triage --task-file TASK.md --read-path ~/app/logs
  python delegate.py run --name docstrings --task-file TASK.md \\
      --write-scope project --write-path ~/app/src --project-root ~/app
  python delegate.py run ... --async            return at once; poll <job>/STATUS
  python delegate.py resume JOBDIR              (re)run a prepared job
  python delegate.py steer JOBDIR --prompt "..."   correct a job in its own session

Prints one JSON object (Status, JobDir, ...). Exit 0 when the job is DONE (or launched with
--async), 1 when it FAILED or hit TIMEOUT, 2 on a usage or setup error.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from local_model import ResolveError, resolve  # noqa: E402

SCRIPT = Path(__file__).resolve()
SKILL_ROOT = SCRIPT.parent.parent
# NOT under ~/.claude -- Claude Code treats that tree as a sensitive path and denies Write/Edit
# inside it, which silently breaks every job.
DELEGATE_ROOT = Path.home() / ".claude-delegate"
CONFIG = DELEGATE_ROOT / "config.json"
LOCK_BASE = DELEGATE_ROOT / ".gpu.lock"
IS_WINDOWS = os.name == "nt"

EFFORTS = ("low", "medium", "high", "xhigh")
ACTIVE_STATES = ("PREPARING", "QUEUED", "RUNNING")

# Denying a bare tool name removes that tool from the model's context entirely, so this list is
# both the security boundary and the main context-size lever for a small model.
BLOCKED_TOOLS = [
    "Bash", "BashOutput", "KillShell", "WebFetch", "WebSearch", "Task", "NotebookEdit",
    "TodoWrite", "ExitPlanMode", "Artifact", "CronCreate", "CronDelete", "CronList",
    "DesignSync", "EnterWorktree", "ExitWorktree", "Monitor", "PushNotification",
    "ReportFindings", "ScheduleWakeup", "SendMessage", "TaskCreate", "TaskGet", "TaskList",
    "TaskOutput", "TaskStop", "TaskUpdate", "Workflow",
]
# Inherited variables that could point the child at cloud auth or flip a presence-checked flag.
# These are read as set-or-not, so they must be REMOVED rather than set to 0.
SCRUB_EXACT = {"DISABLE_TELEMETRY", "DISABLE_ERROR_REPORTING", "DISABLE_AUTOUPDATER",
               "DISABLE_PROMPT_CACHING", "ENABLE_PROMPT_CACHING_1H", "FORCE_PROMPT_CACHING_5M",
               "MAX_THINKING_TOKENS"}
NUDGE = ('You did not write RESULT.md. Write it now, in your current working directory, satisfying the '
         '"## Output contract" section of the brief exactly. Use the Write tool. Do not redo the work and '
         'do not explain -- just write the file.')
RESULT_LINE_RE = re.compile(r'"type"\s*:\s*"result"')
FRONTMATTER_RE = re.compile(r"\A\ufeff?---[ \t]*\r?\n[\s\S]*?\r?\n---[ \t]*(?:\r?\n|\Z)")


class DelegateError(Exception):
    pass


# ----------------------------------------------------------------------------- small helpers

def warn(msg: str) -> None:
    print(f"warning: {msg}", file=sys.stderr)


def now_iso() -> str:
    return datetime.datetime.now().astimezone().isoformat()


def write_text(path: Path, text: str, newline: bool = True) -> None:
    # open() rather than Path.write_text(newline=...), which needs Python 3.10.
    with path.open("w", encoding="utf-8", newline="") as f:
        f.write(text + ("\n" if newline and not text.endswith("\n") else ""))


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except OSError:
        return ""


def load_config(path: Path | None = None) -> dict:
    path = path or CONFIG  # looked up at call time, so the module-level path can be redirected
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise DelegateError(f"Delegate config not found at {path}. Run the installer or copy "
                            "config/config.example.json there.") from None


def config_int(key: str, default: int, minimum: int = 1) -> int:
    """Read one integer live from config.json, so a change applies to the next job."""
    try:
        v = int(json.loads(CONFIG.read_text(encoding="utf-8-sig")).get(key))
        return v if v >= minimum else default
    except (OSError, ValueError, TypeError):
        return default


def set_status(job: Path, value: str) -> None:
    write_text(job / "STATUS", value, newline=False)


def failure_log(job: Path, status: str, note: str = "") -> None:
    # One line per problem, appended to a single file. The point is to notice a model looping on the
    # same failure without opening job directories -- tail this, then fix the brief and resume.
    line = f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S}  {status:<10} {job.name:<28} {note}".rstrip()
    DELEGATE_ROOT.mkdir(parents=True, exist_ok=True)
    with (DELEGATE_ROOT / "failures.log").open("a", encoding="utf-8", newline="") as f:
        f.write(line + "\n")


def resolve_existing(p: str | Path) -> Path:
    # abspath, not resolve(): keep the path the user gave (no symlink, subst or mapped-drive rewrite),
    # because it is what the permission rules and the worker will see.
    q = Path(os.path.abspath(os.path.expanduser(str(p))))
    if not q.exists():
        raise DelegateError(f"Path does not exist: {p}")
    return q


def context_dir(p: Path) -> Path:
    # --add-dir takes directories; a file input contributes its parent.
    return p if p.is_dir() else p.parent


def slash(p: str | Path) -> str:
    return str(p).replace("\\", "/").rstrip("/")


def rule_path(p: str | Path) -> str:
    """A path as a Claude Code permission pattern.

    Windows: `C:/x/y` -- the form every job so far has run with (it matched, see the 2026-12-07
    subtree-deny gotcha). POSIX: a pattern starting with a single `/` is relative to the settings
    file, so an absolute path needs a double slash: `//home/x/y`.
    """
    s = slash(p)
    return s if IS_WINDOWS or not s.startswith("/") else "/" + s


def is_under(child: str | Path, parent: str | Path) -> bool:
    # Case-insensitive only where the filesystem is (Windows); POSIX paths differ by case.
    c, p = (os.path.normcase(slash(x)).replace("\\", "/") for x in (child, parent))
    return c == p or c.startswith(p + "/")


def git(root: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise DelegateError(f"git {' '.join(args)} failed in {root}: {(r.stdout + r.stderr).strip()}")
    return r.stdout


def safe_prompt(text: str) -> str:
    """A prompt starting with '-' is parsed by the CLI as an option: a brief with YAML frontmatter
    ('---') failed three jobs at once on 2026-12-05 ("error: unknown option '---..."). Drop a
    leading frontmatter block (metadata for a vault, not for the worker) and, as a backstop, prefix
    any prompt that still starts with '-'."""
    t = FRONTMATTER_RE.sub("", text, count=1).lstrip()
    return f"Brief:\n{t}" if t.startswith("-") else t


def last_result_line(stdout: str) -> dict | None:
    lines = [ln for ln in stdout.splitlines() if RESULT_LINE_RE.search(ln)]
    if not lines:
        return None
    try:
        return json.loads(lines[-1])
    except ValueError:
        return None


# ----------------------------------------------------------------------------- effort

def model_profile(config: dict, model_id: str) -> dict | None:
    """The 'models' entry whose key is a substring of the model id (first match, case-insensitive)."""
    for key, prof in (config.get("models") or {}).items():
        if key.lower() in model_id.lower():
            return prof
    return None


def resolve_effort(requested: str | None, profile: dict | None, model_id: str) -> str:
    """Explicit > $DELEGATE_EFFORT > the profile's defaultEffort > 'medium' (legacy). Validated
    against the profile's 'efforts' list: a level outside the chat template's set is a 400 on the
    worker's first request, so fail before the job starts."""
    effort = (requested or os.environ.get("DELEGATE_EFFORT")
              or (profile or {}).get("defaultEffort") or "medium")
    allowed = (profile or {}).get("efforts")
    if allowed and effort not in allowed:
        raise DelegateError(f"Effort '{effort}' is not accepted by {model_id} (its chat template takes "
                            f"{' / '.join(allowed)}). See 'models' in {CONFIG}.")
    return effort


# ----------------------------------------------------------------------------- slot lock

def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if IS_WINDOWS:
        # os.kill(pid, 0) would TERMINATE the process on Windows, so ask the kernel instead.
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        k32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        k32.CloseHandle.argtypes = (wintypes.HANDLE,)
        h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ctypes.get_last_error() == 5  # access denied: it exists, it is just not ours
        try:
            code = wintypes.DWORD()
            return bool(k32.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def lock_stale(path: Path, lock_timeout: int) -> bool:
    """Age alone is a bad staleness test: a killed job holds its lock for the full TTL and blocks
    everything behind it. The holder's liveness is the real signal."""
    m = re.search(r"pid=(\d+)", read_text(path))
    if m:
        holder = int(m.group(1))
        if holder == os.getpid():
            return True
        if not pid_alive(holder):
            warn(f"GPU lock {path.name} held by dead process {holder}; reclaiming.")
            return True
        return False
    try:
        age = time.time() - path.stat().st_mtime
    except OSError:
        return False
    if age > lock_timeout:
        warn(f"Removing unparseable GPU lock {path.name} (age {age:.0f}s).")
        return True
    return False


def acquire_slot(lock_timeout: int, wait_sec: int, poll: float = 5.0) -> Path:
    """A counting lock: slots .gpu.lock.1 .. .gpu.lock.N (N = maxConcurrent in config.json, read
    live). O_CREAT|O_EXCL is the atomic claim; holder liveness is the staleness test."""
    deadline = time.monotonic() + wait_sec
    while True:
        slots = config_int("maxConcurrent", 1)
        for i in range(1, slots + 1):
            p = Path(f"{LOCK_BASE}.{i}")
            if p.exists() and lock_stale(p, lock_timeout):
                try:
                    p.unlink()
                except OSError:
                    pass
            try:
                fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except (FileExistsError, PermissionError):
                continue  # slot taken (Windows reports a file mid-delete as PermissionError)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(f"pid={os.getpid()} started={now_iso()}")
            return p
        if time.monotonic() > deadline:
            raise DelegateError(f"Could not acquire one of {slots} GPU lock slots ({LOCK_BASE}.1..{slots}) "
                                f"within {wait_sec}s. All slots are busy. Use --no-lock to override.")
        time.sleep(poll)


def release_slot(p: Path | None) -> None:
    # Release only the slot this process holds -- never another job's.
    if p is not None:
        try:
            p.unlink()
        except OSError:
            pass


# ----------------------------------------------------------------------------- prepare

def build_settings(out_dir: Path, write_abs: list[Path], context_dirs: list[Path]) -> dict:
    """Per-job permissions. An allow-list, not a deny-list: under `acceptEdits` anything not denied
    is auto-approved, including paths never passed to --add-dir (a worker once wrote its output to a
    repo root that way). With defaultMode `default` an unlisted path raises a prompt, and a prompt in
    a non-interactive session is a denial, so writability must be enumerated."""
    allow = []
    for w in [out_dir, *write_abs]:
        p = rule_path(w)
        allow += [f"Write({p})", f"Write({p}/**)", f"Edit({p})", f"Edit({p}/**)"]
    # Deny is a second layer over the read-only context dirs: it beats allow, so a stray overlap
    # between a read path and a write path still resolves read-only.
    deny = ["NotebookEdit"]
    # No ancestor denies, and no deny on a write target's PARENT: Claude Code matches `<dir>/*` and a
    # bare `Edit(<dir>)` against the whole subtree, so either would also deny out/ and every write
    # target below it (2026-12-07: a Project-mode job could write nothing). Stray writes elsewhere
    # are refused anyway: an unlisted path prompts, and a prompt is a denial here.
    for d in context_dirs:
        if any(is_under(d, w) or is_under(w, d) for w in write_abs):
            continue
        p = rule_path(d)
        deny += [f"Write({p})", f"Write({p}/**)", f"Edit({p})", f"Edit({p}/**)"]
    return {"permissions": {"defaultMode": "default", "allow": sorted(set(allow)), "deny": sorted(set(deny))},
            "includeCoAuthoredBy": False}


def prepare_job(a: argparse.Namespace) -> Path:
    config = load_config()
    if not a.task and not a.task_file:
        raise DelegateError("Provide --task <text> or --task-file <path>.")
    task_text = read_text(resolve_existing(a.task_file)) if a.task_file else a.task
    if not task_text.strip():
        raise DelegateError("The task brief is empty.")

    slug = re.sub(r"[^\w\-]", "-", a.name).strip("-").lower() or "job"
    job = DELEGATE_ROOT / "jobs" / f"{datetime.datetime.now():%Y%m%d-%H%M%S}-{slug}"
    out_dir = job / "out"
    out_dir.mkdir(parents=True, exist_ok=True)
    write_text(job / "TASK.md", task_text)
    set_status(job, "PREPARING")

    try:
        return _prepare(a, config, task_text, slug, job, out_dir)
    except Exception:
        if read_text(job / "STATUS") == "PREPARING":
            set_status(job, "FAILED")
        raise


def _prepare(a, config, task_text, slug, job: Path, out_dir: Path) -> Path:
    # --- model: resolve the effort against the model actually chosen, so a bad level fails now
    # instead of as a 400 on the worker's first request.
    try:
        model = resolve(a.tier, a.model, a.base_url, CONFIG)
    except ResolveError as e:
        raise DelegateError(str(e)) from None
    effort = resolve_effort(a.effort, model_profile(config, model["Id"]), model["Id"])

    # --- web search (opt-in): off by default so no other job gets the extra tool or context.
    brave_url = None
    if a.brave_search:
        brave_url = a.brave_search_url or config.get("braveSearchUrl")
        if not brave_url:
            raise DelegateError(f"--brave-search needs an MCP server URL: pass --brave-search-url or set "
                                f"'braveSearchUrl' in {CONFIG}.")

    # --- paths
    read_paths = list(a.read_path or [])
    carry_dir = None
    if a.carry_from:
        prev = resolve_existing(a.carry_from)
        carry_dir = resolve_existing(prev / "out")
        prev_status = read_text(prev / "STATUS").strip()
        if prev_status and prev_status != "DONE":
            warn(f"Carrying from a job whose STATUS is {prev_status} -- its output may be incomplete.")
        read_paths.append(str(carry_dir))
    read_abs = [resolve_existing(p) for p in read_paths if p]
    write_abs = [resolve_existing(p) for p in (a.write_path or []) if p]
    scope = "Project" if a.write_scope.lower() == "project" else "Job"
    if scope == "Project" and not write_abs:
        raise DelegateError("--write-scope project requires --write-path. There is deliberately no blanket "
                            "repo-write mode.")
    if scope == "Job" and write_abs:
        raise DelegateError("--write-path is only meaningful with --write-scope project.")
    context_dirs = sorted({context_dir(p) for p in read_abs + write_abs}, key=str)

    # --- git preflight (Project mode)
    git_root = git_head = None
    if scope == "Project":
        probe = resolve_existing(a.project_root) if a.project_root else context_dir(write_abs[0])
        try:
            git_root = Path(git(probe, "rev-parse", "--show-toplevel").strip())
        except DelegateError:
            raise DelegateError(f"--write-scope project requires a git repo. {probe} is not inside one, so "
                                "there would be no way to review or undo the worker's edits.") from None
        dirty = [ln for ln in git(git_root, "status", "--porcelain").splitlines() if ln.strip()]
        if dirty:
            set_status(job, "DIRTY_TREE")
            failure_log(job, "DIRTY_TREE", f"{len(dirty)} uncommitted entries in {git_root}")
            raise DelegateError(f"Working tree at {git_root} is not clean ({len(dirty)} entries). Project mode "
                                "needs a clean tree so `git diff` is exactly the worker's output and "
                                f"`git checkout .` is a complete undo. Commit or stash first.\nJob dir: {job}")
        git_head = git(git_root, "rev-parse", "HEAD").strip()

    # --- per-job permissions
    write_text(job / "settings.json", json.dumps(build_settings(out_dir, write_abs, context_dirs), indent=2))

    # --- system prompt. Spell out the absolute destination: "your current working directory" is
    # not reliable enough -- a worker resolved it against the git root and dropped RESULT.md there.
    result_abs = out_dir / "RESULT.md"
    if scope == "Project":
        scope_text = ("you are editing a real project in place. You may create and modify files only under: "
                      f"{'; '.join(map(str, write_abs))}. Everything else you can see is READ-ONLY. Make the "
                      "smallest edits that satisfy the brief. RESULT.md must be a MANIFEST, not a copy of your "
                      "work: one line per file you changed, saying what you changed and why. Do not paste "
                      "changed file contents into RESULT.md -- the reviewer reads the diff.")
    else:
        scope_text = ("you may only create and modify files inside your current working directory. Every other "
                      "path you can see is READ-ONLY, including everything under the Inputs section. RESULT.md "
                      "is the deliverable itself, so put the actual work in it.")
    if carry_dir:
        scope_text += (f" The previous step's output is at {carry_dir / 'RESULT.md'} -- read it first; it is "
                       "the starting point for this step.")
    system_text = (read_text(SKILL_ROOT / "assets" / "SYSTEM.md")
                   .replace("{{WRITE_SCOPE}}", scope_text).replace("{{RESULT_PATH}}", str(result_abs)))

    run = {
        "jobDir": str(job), "name": slug, "createdAt": now_iso(),
        "model": model["Id"], "baseUrl": model["BaseUrl"], "tier": model["Tier"],
        "contextLength": model["ContextLength"], "modelState": model["State"],
        "reasoning": a.reasoning, "effort": effort,
        "braveSearch": bool(a.brave_search), "braveSearchUrl": brave_url,
        "writeScope": scope,
        "readPaths": [str(p) for p in read_abs], "writePaths": [str(p) for p in write_abs],
        "contextDirs": [str(p) for p in context_dirs],
        "gitRoot": str(git_root) if git_root else None, "gitHead": git_head,
        "timeoutSec": a.timeout_sec or int(config.get("defaultTimeoutSec") or 900),
        "lockTimeoutSec": int(config.get("lockTimeoutSec") or 1800),
        "authToken": str(config.get("authToken") or ""),
        "systemPrompt": system_text,
        "noLock": bool(a.no_lock),
    }
    write_text(job / "run.json", json.dumps(run, indent=2, ensure_ascii=False))
    return job


# ----------------------------------------------------------------------------- execute

def claude_argv() -> list[str]:
    exe = shutil.which("claude")
    if not exe:
        raise DelegateError("'claude' (the Claude Code CLI) is not on PATH.")
    if IS_WINDOWS and exe.lower().endswith((".cmd", ".bat")):
        # cmd.exe re-parses the arguments and cannot carry the multi-line system prompt intact.
        raise DelegateError(f"'claude' resolves to {exe}, a cmd.exe shim. Install the native Claude Code "
                            "binary (claude.exe) and put it ahead on PATH.")
    return [exe]


def kill_tree(proc: subprocess.Popen) -> None:
    if IS_WINDOWS:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)  # the child leads its own session (start_new_session)
        except (ProcessLookupError, PermissionError):
            pass
    try:
        proc.kill()
    except OSError:
        pass


def run_child(argv: list[str], cwd: Path, env: dict, seconds: int) -> dict:
    """Run one worker turn with a wall-clock limit. Output is drained by threads, so a timeout keeps
    everything streamed so far, and the whole process tree is killed, not just the CLI."""
    proc = subprocess.Popen(argv, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            start_new_session=not IS_WINDOWS)
    bufs: dict[str, list[bytes]] = {"out": [], "err": []}

    def drain(stream, key):
        for chunk in iter(lambda: stream.read(65536), b""):
            bufs[key].append(chunk)

    threads = [threading.Thread(target=drain, args=(proc.stdout, "out"), daemon=True),
               threading.Thread(target=drain, args=(proc.stderr, "err"), daemon=True)]
    for t in threads:
        t.start()
    timed_out = False
    try:
        proc.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        timed_out = True
        kill_tree(proc)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
    for t in threads:
        t.join(timeout=10)
    return {"stdout": b"".join(bufs["out"]).decode("utf-8", "replace"),
            "stderr": b"".join(bufs["err"]).decode("utf-8", "replace"),
            "timed_out": timed_out, "exit": -1 if timed_out else proc.returncode}


def child_env(run: dict) -> dict:
    env = {k: v for k, v in os.environ.items()
           if not (k.upper().startswith(("ANTHROPIC_", "CLAUDE_CODE_")) or k.upper() == "CLAUDECODE"
                   or k.upper() in SCRUB_EXACT)}
    m = str(run["model"])
    env.update({
        "ANTHROPIC_BASE_URL": str(run["baseUrl"]),
        "ANTHROPIC_AUTH_TOKEN": str(run.get("authToken") or ""),
        "ANTHROPIC_API_KEY": str(run.get("authToken") or ""),
        "ANTHROPIC_MODEL": m, "ANTHROPIC_SMALL_FAST_MODEL": m,
        "ANTHROPIC_DEFAULT_OPUS_MODEL": m, "ANTHROPIC_DEFAULT_SONNET_MODEL": m,
        "ANTHROPIC_DEFAULT_HAIKU_MODEL": m,
        "CLAUDE_CODE_ATTRIBUTION_HEADER": "0",
        "ENABLE_PROMPT_CACHING_1H": "1",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "DISABLE_TELEMETRY": "1", "DISABLE_ERROR_REPORTING": "1", "DISABLE_AUTOUPDATER": "1",
        # Standing in for --bare, which we cannot use (it removes Write/Glob/Grep).
        "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1", "CLAUDE_CODE_DISABLE_BUNDLED_SKILLS": "1",
        "CLAUDE_CODE_DISABLE_WORKFLOWS": "1", "CLAUDE_CODE_DISABLE_ARTIFACT": "1",
        "CLAUDE_CODE_DISABLE_AGENT_VIEW": "1", "CLAUDE_CODE_DISABLE_FILE_CHECKPOINTING": "1",
    })
    # Without these the CLI assumes a 200k window and budgets compaction against the wrong size.
    # Both come from the live roster value: MAX_CONTEXT_TOKENS is the ceiling, AUTO_COMPACT_WINDOW
    # the capacity compaction budgets against -- leaving them disagreeing just moves the cliff.
    if run.get("contextLength"):
        env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] = str(int(run["contextLength"]))
        env["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] = str(int(run["contextLength"]))
    # Kept for models/CLI versions that honour a zero budget; no effect on the reference server as of
    # 2026-12-05 (see the effort note in run_job).
    if run.get("reasoning") == "off":
        env["MAX_THINKING_TOKENS"] = "0"
    return env


def base_args(job: Path, run: dict, effort: str) -> list[str]:
    # NOTE: do NOT add --bare. It collapses the toolset to Edit+Read only -- no Write, Glob or Grep --
    # which strands the worker with no way to create RESULT.md. Its other benefits (no hooks, no
    # auto-memory, no CLAUDE.md discovery) are reproduced by the environment instead.
    if run.get("braveSearch"):
        # The server-level pattern covers whatever tools that server exposes.
        mcp = json.dumps({"mcpServers": {"brave-search": {"type": "http", "url": str(run["braveSearchUrl"])}}},
                         separators=(",", ":"))
    else:
        mcp = '{"mcpServers":{}}'
    # Never grant Read/Glob/Grep/Write/Edit here by bare name: a bare name in --allowed-tools is an
    # allow rule for EVERY path, which overrides the path-scoped allow-list in settings.json. That
    # is how a Project-mode worker edited a file outside --write-path (2026-12-07). File access
    # comes from settings.json (writes) and the working directories (reads: cwd + --add-dir).
    allowed = ["mcp__brave-search"] if run.get("braveSearch") else []
    args = ["--disable-slash-commands", "--strict-mcp-config", "--mcp-config", mcp,
            "--settings", str(job / "settings.json"),
            "--append-system-prompt", str(run["systemPrompt"]),
            *(["--allowed-tools", *allowed] if allowed else []), "--disallowed-tools", *BLOCKED_TOOLS,
            "--permission-mode", "default", "--exclude-dynamic-system-prompt-sections",
            "--output-format", "stream-json", "--verbose"]
    for d in run.get("contextDirs") or []:
        args += ["--add-dir", str(d)]
    return args + ["--effort", effort]


def run_job(job: Path, steer: str | None = None) -> dict:
    run = json.loads(read_text(job / "run.json") or "{}")
    if not run:
        raise DelegateError(f"{job} has no run.json; it is not a prepared delegate job.")
    out_dir = job / "out"
    result_path = out_dir / "RESULT.md"
    claude = claude_argv()

    # Effort is sent explicitly: omitting it lets the CLI send its own default ('high'), which some
    # templates reject (qwen3.8). Old run.json files without it re-resolve here.
    # Thinking cannot be forced off through this CLI against a non-Anthropic model id (probed
    # 2026-12-05 with a logging proxy), so for a model whose profile sets 'reasoningOffEffort',
    # --reasoning off means "the lightest thinking level", with a warning.
    profile = model_profile(load_config(), str(run["model"]))
    effort = resolve_effort(run.get("effort") or None, profile, str(run["model"]))
    off = (profile or {}).get("reasoningOffEffort")
    if run.get("reasoning") == "off" and off:
        warn(f"--reasoning off cannot disable thinking on {run['model']} through the CLI; using effort "
             f"'{off}' (its lightest level) instead.")
        effort = str(off)
    args = base_args(job, run, effort)
    env = child_env(run)

    # Steering reuses the existing session; a fresh run starts from the brief.
    if steer:
        prev = read_text(job / "session").strip()
        if not prev:
            raise DelegateError(f"No recorded session for {job}; cannot steer. Run the job first.")
        lead = ["--resume", prev, "-p", safe_prompt(steer)]
    else:
        lead = ["-p", safe_prompt(read_text(job / "TASK.md"))]

    # QUEUED while waiting for a slot; RUNNING (and the stopwatch) only once one is held, so queue
    # time is neither reported as work nor charged to the timeout.
    slot = None
    if not run.get("noLock"):
        set_status(job, "QUEUED")
        try:
            # lockWaitSec (read live), default 600; 7200 on the reference setup so a backlog deeper
            # than the slot count drains instead of failing.
            slot = acquire_slot(int(run.get("lockTimeoutSec") or 1800), config_int("lockWaitSec", 600))
        except DelegateError:
            set_status(job, "FAILED")
            raise
    set_status(job, "RUNNING")
    t0 = time.monotonic()
    timeout = int(run.get("timeoutSec") or 900)
    try:
        r = run_child(claude + lead + args, out_dir, env, timeout)
        stdout, stderr, timed_out, exit_code = r["stdout"], r["stderr"], r["timed_out"], r["exit"]
        # A small model will often do the work and then forget the deliverable. That is a recoverable
        # slip, not a failed job: resume the same session and ask for it once. Cheap, because the
        # whole conversation is still in the server's prefix cache.
        if not timed_out and exit_code == 0 and not result_path.exists():
            sid = (last_result_line(stdout) or {}).get("session_id")
            if sid:
                warn(f"Worker finished without writing RESULT.md; resuming session {sid} to ask for it.")
                remaining = max(120, timeout - int(time.monotonic() - t0))
                r2 = run_child(claude + ["--resume", sid, "-p", NUDGE] + args, out_dir, env, remaining)
                stdout += "\n" + r2["stdout"]
                if r2["stderr"]:
                    stderr += "\n" + r2["stderr"]
                write_text(job / "nudged", sid, newline=False)
                if r2["timed_out"]:
                    timed_out, exit_code = True, -1
                elif r2["exit"] != 0:
                    exit_code = r2["exit"]
    finally:
        release_slot(slot)
    seconds = round(time.monotonic() - t0, 1)

    write_text(job / "stream.jsonl", stdout)
    if stderr:
        write_text(job / "stderr.log", stderr)
    res = last_result_line(stdout)  # the final stream-json line carries turns / denials / is_error
    if res:
        write_text(job / "result.json", json.dumps(res, ensure_ascii=False))

    # Project mode: capture the diff as the cheap review surface. An empty diff is a meaningful result
    # ("the worker changed nothing"), so the files are always written.
    if run.get("writeScope") == "Project" and run.get("gitRoot"):
        root = Path(run["gitRoot"])
        for name, gargs in (("diff.stat", ("diff", "--stat")), ("diff.patch", ("diff",)),
                            ("changed.txt", ("status", "--porcelain"))):
            try:
                write_text(job / name, git(root, *gargs))
            except DelegateError as e:
                write_text(job / name, f"# {e}")

    has_result = result_path.exists()
    if res and res.get("session_id"):
        write_text(job / "session", str(res["session_id"]), newline=False)
    status = "TIMEOUT" if timed_out else "FAILED" if exit_code != 0 or not has_result else "DONE"
    set_status(job, status)

    # Log anything that needed intervention, including a DONE that only got there via the nudge --
    # a job that repeatedly needs nudging is a brief that needs rewriting.
    turns = res.get("num_turns", "?") if res else "?"
    denials = len(res.get("permission_denials") or []) if res else "?"
    if status != "DONE":
        why = (f"hit {timeout}s timeout" if timed_out else
               "no RESULT.md even after nudge" if not has_result else f"exit {exit_code}")
        failure_log(job, status, f"turns={turns} denials={denials}  {why}  -- {job}")
    elif (job / "nudged").exists():
        failure_log(job, "NUDGED", f"turns={turns} denials={denials}  forgot RESULT.md, recovered  -- {job}")

    return {"Status": status, "JobDir": str(job), "Model": run["model"], "WriteScope": run.get("writeScope"),
            "Seconds": seconds, "ExitCode": exit_code, "ResultPath": str(result_path) if has_result else None}


def launch_async(job: Path) -> dict:
    """Start `delegate.py resume <job>` detached, so it outlives this process and its console."""
    set_status(job, "QUEUED")
    log = (job / "runner.log").open("ab")
    kw: dict = {"stdin": subprocess.DEVNULL, "stdout": log, "stderr": log, "cwd": str(job)}
    argv = [sys.executable, str(SCRIPT), "resume", str(job)]
    if IS_WINDOWS:
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        try:  # leave the caller's job object, if it allows that, so closing the caller does not kill us
            subprocess.Popen(argv, creationflags=flags | 0x01000000, **kw)  # CREATE_BREAKAWAY_FROM_JOB
        except OSError:
            subprocess.Popen(argv, creationflags=flags, **kw)
    else:
        subprocess.Popen(argv, start_new_session=True, **kw)
    log.close()
    return {"Status": "QUEUED", "JobDir": str(job), "StatusFile": str(job / "STATUS"),
            "ResultPath": str(job / "out" / "RESULT.md"),
            "Hint": "Poll STATUS until it reads DONE / FAILED / TIMEOUT, then read RESULT.md."}


# ----------------------------------------------------------------------------- cli

def parse(argv: list[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="prepare and run a new job")
    src = r.add_mutually_exclusive_group(required=True)
    src.add_argument("--task", help="the brief as text")
    src.add_argument("--task-file", help="the brief as a markdown file")
    r.add_argument("--name", default="job")
    r.add_argument("--tier", default="default")
    r.add_argument("--model", help="exact model id; overrides --tier")
    r.add_argument("--read-path", action="extend", nargs="+", default=[], metavar="PATH",
                   help="granted read-only; a file contributes its parent directory")
    r.add_argument("--carry-from", metavar="JOBDIR", help="grant read access to a previous job's out/")
    r.add_argument("--brave-search", action="store_true", help="give the worker a web-search MCP server")
    r.add_argument("--brave-search-url", default="")
    r.add_argument("--write-scope", default="job", type=str.lower, choices=["job", "project"])
    r.add_argument("--write-path", action="extend", nargs="+", default=[], metavar="PATH")
    r.add_argument("--project-root")
    r.add_argument("--reasoning", default="on", choices=["on", "off"])
    r.add_argument("--effort", choices=EFFORTS, help="default: the model profile's defaultEffort")
    r.add_argument("--timeout-sec", type=int, help="wall clock once a slot is held; default from config")
    r.add_argument("--base-url")
    r.add_argument("--async", dest="run_async", action="store_true", help="return at once; poll STATUS")
    r.add_argument("--no-lock", action="store_true", help="skip the slot lock")
    rs = sub.add_parser("resume", help="run (or re-run) a prepared job")
    rs.add_argument("job")
    st = sub.add_parser("steer", help="send a correction into a job's own session")
    st.add_argument("job")
    st.add_argument("--prompt", required=True)
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    a = parse(argv)
    try:
        if a.cmd == "resume":
            out = run_job(resolve_existing(a.job))
        elif a.cmd == "steer":
            job = resolve_existing(a.job)
            # Append the correction so the job dir stays a full record of what was actually asked.
            with (job / "TASK.md").open("a", encoding="utf-8", newline="") as f:
                f.write(f"\n---\n\n## Correction (steered {datetime.datetime.now():%Y-%m-%d %H:%M})\n\n{a.prompt}\n")
            out = run_job(job, steer=a.prompt)
        else:
            job = prepare_job(a)
            out = launch_async(job) if a.run_async else run_job(job)
    except DelegateError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(json.dumps(out, indent=1))
    return 0 if out["Status"] in ("DONE", "QUEUED") else 1


if __name__ == "__main__":
    sys.exit(main())
