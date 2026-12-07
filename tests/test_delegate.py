"""Tests for skills/delegate-local/scripts/{local_model,delegate}.py.

No real model or network: a mock /v1/models server on localhost and a fake `claude`
(tests/fake_claude.py) stand in. Run: python -m unittest discover -s tests
"""

import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "skills" / "delegate-local" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import delegate  # noqa: E402
import local_model  # noqa: E402

ROSTER = {"data": [
    # Listed first and not loaded: must lose the tie-break to the loaded qwen4 below.
    {"id": "qwen3.8-27b-vllm", "context_length": 131072, "capabilities": {"function_calling": True},
     "status": {"value": "unloaded"}},
    {"id": "qwen4-35b-a3b", "context_length": 262144, "capabilities": {"function_calling": True},
     "status": {"value": "loaded"}},
    {"id": "nuextract3", "context_length": 32768, "capabilities": {"function_calling": False},
     "status": {"value": "loaded"}},
    {"id": "mystery-model"},  # no capability info: kept on a basic roster
]}


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path == "/v1/models":
            body = json.dumps(ROSTER).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *a):
        pass


class MockServer:
    def __enter__(self):
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        return self

    def __exit__(self, *a):
        self.srv.shutdown()
        self.srv.server_close()


def write_config(path: Path, url: str, **extra) -> None:
    cfg = {"baseUrl": url, "authToken": "test", "defaultTimeoutSec": 60, "lockTimeoutSec": 60,
           "maxConcurrent": 2, "lockWaitSec": 5,
           "tiers": {"default": ["qwen4-35b-a3b", "qwen3.8-27b"], "fallback": ["not-on-roster", "qwen3.8"],
                     "broad": ["qwen"], "mystery": ["mystery"], "nothing": ["nope"]},
           "models": {"qwen4": {"efforts": ["low", "high", "xhigh"], "defaultEffort": "high",
                                "reasoningOffEffort": "low"},
                      "qwen3.8": {"efforts": ["low", "medium", "xhigh"], "defaultEffort": "medium"}}}
    cfg.update(extra)
    path.write_text(json.dumps(cfg), encoding="utf-8")


# ----------------------------------------------------------------------------- model ranking

class ModelRanking(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = MockServer().__enter__()
        cls.tmp = tempfile.TemporaryDirectory()
        cls.cfg = Path(cls.tmp.name) / "config.json"
        write_config(cls.cfg, cls.server.url)

    @classmethod
    def tearDownClass(cls):
        cls.server.__exit__()
        cls.tmp.cleanup()

    def tier(self, t):
        return local_model.resolve(tier=t, config_path=self.cfg)

    def test_first_preference_and_roster_fields(self):
        r = self.tier("default")
        self.assertEqual(r["Id"], "qwen4-35b-a3b")
        self.assertEqual(r["ContextLength"], 262144)
        self.assertEqual(r["RosterSource"], "/v1/models")

    def test_fallthrough_tiebreak_and_unknown_caps(self):
        self.assertEqual(self.tier("fallback")["Id"], "qwen3.8-27b-vllm")
        self.assertEqual(self.tier("broad")["Id"], "qwen4-35b-a3b")  # loaded wins inside one preference
        self.assertEqual(self.tier("mystery")["Id"], "mystery-model")

    def test_refusals(self):
        for kw, pat in (({"model": "nuextract3"}, "cannot be used"), ({"model": "ghost"}, "is not on"),
                        ({"tier": "nothing"}, "matched nothing"), ({"tier": "undefined"}, "is not defined")):
            with self.assertRaisesRegex(local_model.ResolveError, pat):
                local_model.resolve(config_path=self.cfg, **kw)

    def test_explicit_model_case_insensitive(self):
        r = local_model.resolve(model="QWEN3.8-27B-VLLM", config_path=self.cfg)
        self.assertEqual((r["Id"], r["Tier"]), ("qwen3.8-27b-vllm", "explicit"))


# ----------------------------------------------------------------------------- pure helpers

class Helpers(unittest.TestCase):
    def test_safe_prompt(self):
        self.assertEqual(delegate.safe_prompt("---\ntitle: x\n---\n# Brief\n"), "# Brief\n")
        self.assertEqual(delegate.safe_prompt("\ufeff---\na: 1\n---\r\nbody"), "body")
        self.assertEqual(delegate.safe_prompt("- item"), "Brief:\n- item")
        self.assertEqual(delegate.safe_prompt("# plain"), "# plain")

    def test_rule_path(self):
        if delegate.IS_WINDOWS:
            self.assertEqual(delegate.rule_path("C:\\a\\b\\"), "C:/a/b")
        else:
            self.assertEqual(delegate.rule_path("/home/a/b/"), "//home/a/b")

    def test_is_under(self):
        root = "C:\\r" if delegate.IS_WINDOWS else "/r"
        self.assertTrue(delegate.is_under(root + "/src/x", root))
        self.assertTrue(delegate.is_under(root, root))
        self.assertFalse(delegate.is_under(root + "x/y", root))
        self.assertEqual(delegate.is_under(root.upper() + "/SRC", root.lower()), delegate.IS_WINDOWS)

    def test_resolve_effort(self):
        prof = {"efforts": ["low", "high"], "defaultEffort": "high"}
        self.assertEqual(delegate.resolve_effort(None, prof, "m"), "high")
        self.assertEqual(delegate.resolve_effort("low", prof, "m"), "low")
        with self.assertRaisesRegex(delegate.DelegateError, "not accepted"):
            delegate.resolve_effort("medium", prof, "m")
        self.assertEqual(delegate.resolve_effort(None, None, "m"), "medium")

    def test_settings_allow_write_deny_read(self):
        base = Path(tempfile.gettempdir())
        out, src, logs = base / "job" / "out", base / "repo" / "src", base / "logs"
        s = delegate.build_settings(out, [src], [logs, src])["permissions"]
        rp = delegate.rule_path
        self.assertIn(f"Write({rp(out)}/**)", s["allow"])
        self.assertIn(f"Edit({rp(src)}/**)", s["allow"])
        self.assertIn(f"Write({rp(logs)}/**)", s["deny"])
        self.assertFalse(any(rp(src) in d for d in s["deny"]), "a write target must never be denied")
        self.assertEqual(s["defaultMode"], "default")


# ----------------------------------------------------------------------------- slot lock

class Lock(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.saved = (delegate.CONFIG, delegate.LOCK_BASE)
        delegate.CONFIG, delegate.LOCK_BASE = root / "config.json", root / ".gpu.lock"
        write_config(delegate.CONFIG, "http://unused", maxConcurrent=2)

    def tearDown(self):
        delegate.CONFIG, delegate.LOCK_BASE = self.saved
        self.tmp.cleanup()

    def test_counting_slots_and_release(self):
        # A slot naming this very process counts as stale (a re-run reclaims its own slot), so make
        # each held slot look like it belongs to a live foreign process: this test's parent.
        a = delegate.acquire_slot(60, 1, poll=0.05)
        a.write_text(f"pid={os.getppid()} started=x", encoding="utf-8")
        b = delegate.acquire_slot(60, 1, poll=0.05)
        b.write_text(f"pid={os.getppid()} started=x", encoding="utf-8")
        self.assertNotEqual(a, b)
        with self.assertRaisesRegex(delegate.DelegateError, "Could not acquire"):
            delegate.acquire_slot(60, 0, poll=0.05)
        delegate.release_slot(a)
        self.assertFalse(a.exists())

    def test_dead_holder_reclaimed(self):
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()
        for i in (1, 2):
            Path(f"{delegate.LOCK_BASE}.{i}").write_text(f"pid={p.pid} started=x", encoding="utf-8")
        got = delegate.acquire_slot(60, 1, poll=0.05)
        self.assertIn(f"pid={os.getpid()}", got.read_text(encoding="utf-8"))

    def test_pid_alive(self):
        self.assertTrue(delegate.pid_alive(os.getpid()))
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()
        self.assertFalse(delegate.pid_alive(p.pid))


# ----------------------------------------------------------------------------- end to end

class EndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = MockServer().__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.server.__exit__()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.saved = (delegate.DELEGATE_ROOT, delegate.CONFIG, delegate.LOCK_BASE, delegate.claude_argv)
        delegate.DELEGATE_ROOT = self.root / "delegate"
        delegate.DELEGATE_ROOT.mkdir()
        delegate.CONFIG = delegate.DELEGATE_ROOT / "config.json"
        delegate.LOCK_BASE = delegate.DELEGATE_ROOT / ".gpu.lock"
        delegate.claude_argv = lambda: [sys.executable, str(HERE / "fake_claude.py")]
        write_config(delegate.CONFIG, self.server.url)
        self.log = self.root / "calls.jsonl"
        os.environ["FAKE_CLAUDE_LOG"] = str(self.log)
        self.inputs = self.root / "inputs"
        self.inputs.mkdir()
        (self.inputs / "a.log").write_text("x\n", encoding="utf-8")
        self.brief = self.root / "brief.md"
        self.brief.write_text("---\ntags: [x]\n---\n# Brief\n## Output contract\n`## Summary`\n", encoding="utf-8")

    def tearDown(self):
        (delegate.DELEGATE_ROOT, delegate.CONFIG, delegate.LOCK_BASE, delegate.claude_argv) = self.saved
        for k in ("FAKE_CLAUDE_LOG", "FAKE_CLAUDE_MODE"):
            os.environ.pop(k, None)
        self.tmp.cleanup()

    def calls(self):
        return [json.loads(x) for x in self.log.read_text(encoding="utf-8").splitlines()]

    def job(self, mode="ok", *extra):
        os.environ["FAKE_CLAUDE_MODE"] = mode
        a = delegate.parse(["run", "--name", "Demo Job", "--task-file", str(self.brief),
                            "--read-path", str(self.inputs / "a.log"), *extra])
        return delegate.run_job(delegate.prepare_job(a))

    def test_job_scope_done(self):
        out = self.job()
        job = Path(out["JobDir"])
        self.assertEqual(out["Status"], "DONE")
        self.assertEqual((job / "STATUS").read_text(encoding="utf-8"), "DONE")
        self.assertTrue(job.name.endswith("-demo-job"))
        run = json.loads((job / "run.json").read_text(encoding="utf-8"))
        self.assertEqual((run["model"], run["effort"], run["writeScope"]), ("qwen4-35b-a3b", "high", "Job"))
        self.assertEqual((job / "session").read_text(encoding="utf-8"), "sess-1")
        self.assertTrue((job / "result.json").exists())
        call = self.calls()[0]
        argv = call["argv"]
        self.assertEqual(Path(call["cwd"]).resolve(), (job / "out").resolve())
        self.assertEqual(argv[argv.index("-p") + 1], "# Brief\n## Output contract\n`## Summary`\n")  # frontmatter gone
        self.assertEqual(argv[argv.index("--effort") + 1], "high")
        self.assertEqual(argv[argv.index("--add-dir") + 1], str(self.inputs))
        self.assertIn("Bash", argv[argv.index("--disallowed-tools") + 1:])
        self.assertEqual(call["env"]["ANTHROPIC_MODEL"], "qwen4-35b-a3b")
        self.assertEqual(call["env"]["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "262144")
        self.assertEqual(list(delegate.DELEGATE_ROOT.glob(".gpu.lock.*")), [], "slot released")

    def test_env_scrubbed(self):
        os.environ["ANTHROPIC_API_KEY"] = "cloud-secret"
        os.environ["CLAUDE_CODE_SOMETHING"] = "1"
        try:
            self.job()
        finally:
            os.environ.pop("ANTHROPIC_API_KEY")
            os.environ.pop("CLAUDE_CODE_SOMETHING")
        env = self.calls()[0]["env"]
        self.assertEqual(env["ANTHROPIC_API_KEY"], "test")
        self.assertNotIn("CLAUDE_CODE_SOMETHING", env)

    def test_forgotten_result_is_nudged(self):
        out = self.job("forget")
        job = Path(out["JobDir"])
        self.assertEqual(out["Status"], "DONE")
        self.assertTrue((job / "nudged").exists())
        self.assertIn("--resume", self.calls()[1]["argv"])
        self.assertIn("NUDGED", (delegate.DELEGATE_ROOT / "failures.log").read_text(encoding="utf-8"))

    def test_timeout_kills_and_keeps_partial_output(self):
        t0 = time.monotonic()
        out = self.job("sleep", "--timeout-sec", "2")
        self.assertLess(time.monotonic() - t0, 30)
        job = Path(out["JobDir"])
        self.assertEqual(out["Status"], "TIMEOUT")
        self.assertIn('"init"', (job / "stream.jsonl").read_text(encoding="utf-8"))
        self.assertIn("TIMEOUT", (delegate.DELEGATE_ROOT / "failures.log").read_text(encoding="utf-8"))

    def test_failed_exit(self):
        self.assertEqual(self.job("fail")["Status"], "FAILED")

    def test_bad_effort_fails_before_running(self):
        with self.assertRaisesRegex(delegate.DelegateError, "not accepted"):
            self.job("ok", "--effort", "medium")
        self.assertFalse(self.log.exists())
        status = next(delegate.DELEGATE_ROOT.glob("jobs/*/STATUS")).read_text(encoding="utf-8")
        self.assertEqual(status, "FAILED")

    def test_reasoning_off_maps_to_lightest_effort(self):
        self.job("ok", "--reasoning", "off")
        call = self.calls()[0]
        self.assertEqual(call["argv"][call["argv"].index("--effort") + 1], "low")
        self.assertEqual(call["env"]["MAX_THINKING_TOKENS"], "0")

    def test_steer_resumes_session(self):
        job = Path(self.job()["JobDir"])
        rc = delegate.main(["steer", str(job), "--prompt", "fix it"])
        self.assertEqual(rc, 0)
        argv = self.calls()[1]["argv"]
        self.assertEqual(argv[argv.index("--resume") + 1], "sess-1")
        self.assertIn("## Correction", (job / "TASK.md").read_text(encoding="utf-8"))

    def test_project_scope(self):
        repo = self.root / "repo"
        (repo / "src").mkdir(parents=True)
        (repo / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
        g = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        subprocess.run(g + ["add", "-A"], check=True)
        subprocess.run(g + ["commit", "-qm", "init"], check=True)
        extra = ["--write-scope", "project", "--write-path", str(repo / "src")]
        out = self.job("ok", *extra)
        job = Path(out["JobDir"])
        self.assertEqual(out["Status"], "DONE")
        for f in ("diff.stat", "diff.patch", "changed.txt"):
            self.assertTrue((job / f).exists(), f)
        allow = json.loads((job / "settings.json").read_text(encoding="utf-8"))["permissions"]["allow"]
        self.assertIn(f"Edit({delegate.rule_path(repo / 'src')}/**)", allow)
        # A dirty tree is refused before anything runs.
        (repo / "src" / "a.py").write_text("x = 2\n", encoding="utf-8")
        with self.assertRaisesRegex(delegate.DelegateError, "not clean"):
            self.job("ok", *extra)

    def test_write_path_needs_project_scope(self):
        with self.assertRaisesRegex(delegate.DelegateError, "only meaningful"):
            self.job("ok", "--write-path", str(self.inputs))


if __name__ == "__main__":
    unittest.main()
