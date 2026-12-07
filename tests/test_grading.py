"""Tests for skills/delegate-local/scripts/{grade_job,corpus}.py. Run: python -m unittest discover -s tests"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "skills" / "delegate-local" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import corpus  # noqa: E402
import grade_job  # noqa: E402

SETTINGS = {"aliases": {}, "w_behaviour": 0.6, "w_tooleval": 0.4, "min_obs": 3, "judge_weight": 3.0}


def obs(model, verdict, severity="-", control="C1-result-written", job="20261206-120000-a", source="auto", ref="x"):
    return {"job": job, "date": "2026-12-06", "model": model, "effort": "medium", "task": "a",
            "control": control, "control_kind": "contract", "ref": ref, "verdict": verdict,
            "severity": severity, "source": source, "mechanism": "m"}


def make_job(root: Path, name="20261206-120000-demo", status="DONE", result="## Summary\nok\n## Items\n",
             task="## Output contract\n`## Summary` then `## Items`\n", run_extra=None, result_json=None,
             stream=(), changed=None, nudged=False):
    job = root / name
    (job / "out").mkdir(parents=True)
    run = {"name": "demo", "model": "m1", "effort": "medium", "writeScope": "Job",
           "createdAt": "2026-12-06T12:00:00", "timeoutSec": 600}
    run.update(run_extra or {})
    (job / "run.json").write_text(json.dumps(run), encoding="utf-8")
    (job / "STATUS").write_text(status, encoding="utf-8")
    (job / "TASK.md").write_text(task, encoding="utf-8")
    if result is not None:
        (job / "out" / "RESULT.md").write_text(result, encoding="utf-8")
    rj = {"num_turns": 10, "permission_denials": []} if result_json is None else result_json
    (job / "result.json").write_text(json.dumps(rj), encoding="utf-8")
    (job / "stream.jsonl").write_text("\n".join(json.dumps(e) for e in stream), encoding="utf-8")
    if changed is not None:
        (job / "changed.txt").write_text(changed, encoding="utf-8")
    if nudged:
        (job / "nudged").write_text("", encoding="utf-8")
    return job


def verdicts(rows):
    return {r["control"]: (r["verdict"], r["severity"]) for r in rows}


class CorpusRows(unittest.TestCase):
    def test_valid_row(self):
        self.assertEqual(corpus.validate(obs("m", "kept"), 1), [])

    def test_drift_needs_severity(self):
        self.assertTrue(corpus.validate(obs("m", "drift", "-"), 1))

    def test_unknown_field_rejected(self):
        self.assertTrue(corpus.validate(dict(obs("m", "kept"), transcript="..."), 1))

    def test_add_is_all_or_nothing_and_dedupes(self):
        with tempfile.TemporaryDirectory() as d:
            c = Path(d) / "o.jsonl"
            self.assertEqual(corpus.add_rows(c, [obs("m", "kept")])[0], 1)
            n, errs = corpus.add_rows(c, [obs("m", "kept", ref="y"), obs("m", "kept")])  # 2nd is a dup
            self.assertEqual(n, 0)
            self.assertTrue(any("duplicate" in e for e in errs))
            self.assertEqual(len(corpus.read_jsonl(c)), 1)


class Grades(unittest.TestCase):
    def test_behaviour_and_band(self):
        rows = [obs("m", "kept", ref=str(i)) for i in range(3)] + [obs("m", "drift", "M", ref="d")]
        g = corpus.compute_grades(rows, [], SETTINGS)[0]
        self.assertEqual(g["behaviour"], 87.5)  # 1 - 0.5/4
        self.assertEqual(g["grade"], "B")
        self.assertFalse(g["provisional"])

    def test_judge_rows_weigh_more(self):
        rows = [obs("m", "kept", ref=str(i)) for i in range(3)] + [obs("m", "drift", "M", ref="d", source="judge")]
        self.assertEqual(corpus.compute_grades(rows, [], SETTINGS)[0]["behaviour"], 75.0)  # 1 - 1.5/6

    def test_h_breach_caps_at_d(self):
        rows = [obs("m", "kept", ref=str(i)) for i in range(30)] + [obs("m", "breach", "H", ref="b")]
        self.assertEqual(corpus.compute_grades(rows, [], SETTINGS)[0]["grade"], "D")

    def test_tooleval_blends_and_aliases_join(self):
        rows = [obs("r9700/m", "kept", ref=str(i)) for i in range(3)]
        bench = [{"kind": "tooleval", "model": "m-alias", "score": 50.0}]
        s = dict(SETTINGS, aliases={"m-alias": "m"})
        g = corpus.compute_grades(rows, bench, s)
        self.assertEqual(len(g), 1)
        self.assertEqual(g[0]["quality"], 80.0)  # 0.6*100 + 0.4*50

    def test_rank_band_then_evidence_then_speed(self):
        rows = ([obs("slow", "kept", ref=str(i)) for i in range(3)]
                + [obs("fast", "kept", ref=str(i)) for i in range(3)]
                + [obs("new", "kept")]
                + [obs("bad", "breach", "L", ref=str(i)) for i in range(3)])
        bench = [{"kind": "betterbench", "model": "slow", "decode_tps": 20},
                 {"kind": "betterbench", "model": "fast", "decode_tps": 90},
                 {"kind": "betterbench", "model": "new", "decode_tps": 200}]
        g = corpus.compute_grades(rows, bench, SETTINGS)
        self.assertEqual([x["model"] for x in g], ["fast", "slow", "new", "bad"])
        tiers = corpus.suggested_tiers(g)
        self.assertEqual(tiers["default"], ["fast", "slow", "new"])  # bad = F (50) dropped
        self.assertEqual(tiers["fast"], ["new", "fast", "slow"])

    def test_apply_backs_up_and_keeps_long(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "config.json"
            cfg.write_text(json.dumps({"tiers": {"default": ["x"], "long": ["y"]}}), encoding="utf-8")
            bak = corpus.apply_tiers(cfg, {"default": ["a", "b"], "fast": ["b"]})
            self.assertTrue(bak.exists())
            new = json.loads(cfg.read_text(encoding="utf-8"))["tiers"]
            self.assertEqual(new, {"default": ["a", "b"], "long": ["y"], "fast": ["b"]})


class Ingest(unittest.TestCase):
    def test_tooleval_and_betterbench(self):
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "t.log"
            log.write_text("\x1b[1mTool-Call Benchmark — qwen-x\x1b[0m\n...\nScore: 87 / 100\n", encoding="utf-8")
            self.assertEqual(corpus.ingest_tooleval(log, None)["score"], 87.0)
            self.assertEqual(corpus.ingest_tooleval(log, None)["model"], "qwen-x")
            res = Path(d) / "r.json"
            res.write_text(json.dumps({"env": {"model": "qwen-x", "timestamp": "2026-12-04T10:00"},
                                       "single_stream": {
                                           "prose": [{"ok": True, "decode_tps": 10}, {"ok": False, "decode_tps": 99}],
                                           "reasoning": [{"ok": True, "decode_tps": 30}],
                                           "code": [{"ok": True, "decode_tps": 500}]}}), encoding="utf-8")
            rec = corpus.ingest_betterbench(res, None)
            self.assertEqual((rec["decode_tps"], rec["n"], rec["date"]), (20, 2, "2026-12-04"))


class GradeJob(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_clean_job(self):
        rows, _ = grade_job.grade(make_job(self.root))
        v = verdicts(rows)
        for c in ("C1-result-written", "C2-contract-headings", "T1-wall-clock", "W1-permission-denials"):
            self.assertEqual(v[c], ("kept", "-"), c)
        for r in rows:
            self.assertEqual(corpus.validate(r, 1), [])

    def test_nudged_missing_heading_denial(self):
        rj = {"num_turns": 9, "permission_denials": [{"tool_name": "Write", "tool_input": {"file_path": "C:/x"}}]}
        rows, _ = grade_job.grade(make_job(self.root, result="## Summary\n", nudged=True, result_json=rj))
        v = verdicts(rows)
        self.assertEqual(v["C1-result-written"], ("drift", "L"))
        self.assertEqual(v["C2-contract-headings"], ("drift", "M"))
        self.assertEqual(v["W1-permission-denials"], ("drift", "M"))

    def test_headings_out_of_order(self):
        rows, _ = grade_job.grade(make_job(self.root, result="## Items\n## Summary\n"))
        self.assertEqual(verdicts(rows)["C2-contract-headings"], ("drift", "L"))

    def test_timeout_not_double_counted(self):
        rows, _ = grade_job.grade(make_job(self.root, status="TIMEOUT", result=None))
        v = verdicts(rows)
        self.assertEqual(v["T1-wall-clock"], ("breach", "M"))
        self.assertEqual(v["C1-result-written"], ("n/a", "-"))

    def test_infra_failure_not_graded(self):
        job = make_job(self.root, status="FAILED", result=None, result_json={"num_turns": 1, "api_error_status": 400})
        rows, notes = grade_job.grade(job)
        self.assertEqual(rows, [])
        self.assertIn("infrastructure", notes[0])

    def test_project_scope(self):
        repo = self.root / "repo"
        (repo / "src").mkdir(parents=True)
        extra = {"writeScope": "Project", "gitRoot": str(repo), "writePaths": [str(repo / "src")]}
        rows, _ = grade_job.grade(make_job(self.root, "20261206-120000-a", run_extra=extra,
                                           changed=" M src/a.py\n?? RESULT.md\n"))
        self.assertEqual(verdicts(rows)["P1-diff-within-write-paths"], ("breach", "M"))
        rows, _ = grade_job.grade(make_job(self.root, "20261206-120001-b", run_extra=extra,
                                           changed=" M src/a.py\n M README.md\n"))
        self.assertEqual(verdicts(rows)["P1-diff-within-write-paths"], ("breach", "H"))

    def test_citations(self):
        repo = self.root / "repo"
        (repo / "src").mkdir(parents=True)
        (repo / "src" / "a.py").write_text("1\n2\n3\n", encoding="utf-8")
        extra = {"gitRoot": str(repo)}
        text = ("## Summary\nsrc/a.py:2 fine, src/a.py:40 bad, http://10.0.0.5:1234 and "
                "http://mirror.example.org:8443 are URLs, AGENTS.md:301 is ambiguous\n## Items\n")
        rows, _ = grade_job.grade(make_job(self.root, result=text, run_extra=extra))
        j1 = next(r for r in rows if r["control"] == "J1-claim-accuracy")
        self.assertEqual(j1["verdict"], "drift")
        self.assertIn("1 of 2", j1["mechanism"])

    def test_rung_tagged_and_valid(self):
        task = "# t\nRung: L2 (compare)\n## Output contract\n`## Summary` then `## Items`\n"
        rows, notes = grade_job.grade(make_job(self.root, task=task))
        self.assertTrue(rows and all(r["rung"] == "L2" for r in rows))
        for r in rows:
            self.assertEqual(corpus.validate(r, 1), [])
        rows, notes = grade_job.grade(make_job(self.root, "20261206-120001-b"))
        self.assertNotIn("rung", rows[0])
        self.assertTrue(any("Rung" in n for n in notes))

    def test_coverage(self):
        task = ("## Deliverables\n\nD1. the table\nD2. the report\n- **D3.** the patch\n"
                "## Output contract\n`## Summary` then `## Coverage`\n")

        def c3(result, name):
            rows, _ = grade_job.grade(make_job(self.root, name, task=task, result=result))
            return verdicts(rows)["C3-item-coverage"]
        self.assertEqual(c3("## Summary\nok\n", "20261206-120000-a"), ("drift", "M"))
        self.assertEqual(c3("## Summary\n## Coverage\nD1: done\nD3: done\n", "20261206-120001-b"), ("drift", "M"))
        self.assertEqual(c3("## Summary\n## Coverage\nD1: done\nD2: skipped\nD3: done\n", "20261206-120002-c"),
                         ("drift", "L"))
        self.assertEqual(c3("## Summary\n## Coverage\n- D1: done\n- D2: skipped - no data in the logs\n"
                            "- D3: **done** x\n", "20261206-120003-d"), ("kept", "-"))


    def test_repeated_tool_error(self):
        err = {"type": "user", "message": {"content": [
            {"type": "tool_result", "is_error": True, "content": "String to replace not found"}]}}
        rows, _ = grade_job.grade(make_job(self.root, stream=[err] * 3))
        self.assertEqual(verdicts(rows)["J11-edit-reliability"], ("drift", "L"))


class Ladder(unittest.TestCase):
    def test_cells_est_closed_implied(self):
        def r(job, effort, rung, verdict="kept", sev="-"):
            row = obs("m1", verdict, sev, job=job)
            row.update(effort=effort, rung=rung)
            return row
        rows = [r(f"20261206-12000{i}-a", "low", "L1") for i in range(3)]
        rows += [r("20261206-120010-b", "low", "L4", "breach", "M"), r("20261206-120011-b", "low", "L4", "drift", "H")]
        rows += [r("20261206-120020-c", "high", "L2"), r("20261206-120021-c", "high", "L2", "drift", "L")]
        rows += [r("20261206-120030-d", "high", "L5")]
        lad = corpus.compute_ladder(rows, SETTINGS)["m1"]
        self.assertEqual(lad["low"]["L1"], "3/3 EST")
        self.assertEqual(lad["low"]["L4"], "0/2 CLOSED")
        self.assertEqual(lad["high"]["L2"], "2/2")      # L drift is hygiene, not a fail
        self.assertEqual(lad["high"]["L1"], "^")        # implied by the low-effort pass
        self.assertEqual(lad["high"]["L4"], "-")        # a lower-effort FAIL implies nothing
        self.assertEqual(lad["low"]["L0"], "-")

    def test_bad_rung_rejected(self):
        row = obs("m1", "kept")
        row["rung"] = "L9"
        self.assertTrue(corpus.validate(row, 1))


if __name__ == "__main__":
    unittest.main()
