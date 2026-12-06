"""Tests for local-deep-research's grading gate (validate_frontmatter.py).

Runs the validator as a subprocess against a copy of examples/research/..., first unchanged
(must pass), then with one defect injected per test (must fail with the expected message).

    python -m unittest discover -s tests -v
"""
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parent.parent
VALIDATOR = REPO / "skills" / "local-deep-research" / "scripts" / "validate_frontmatter.py"
EXAMPLE = REPO / "examples" / "research" / "prompt-caching-costs-20261206"
SRC_A = "topics/anthropic-caching/sources/20261206-vendor-caching-docs.md"


class ValidatorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.root = self.tmp / EXAMPLE.name
        shutil.copytree(EXAMPLE, self.root)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_validator(self, path=None):
        # -X utf8: the validator's messages contain non-ASCII (em dashes); without it Windows
        # prints them in the console code page and the UTF-8 decode here fails.
        p = subprocess.run([sys.executable, "-I", "-X", "utf8", str(VALIDATOR), str(path or self.root)],
                           capture_output=True, text=True, encoding="utf-8")
        return p.returncode, p.stdout + p.stderr

    def edit(self, rel, old, new):
        f = self.root / rel
        text = f.read_text(encoding="utf-8")
        self.assertIn(old, text, f"fixture drifted: {old!r} not in {rel}")
        f.write_text(text.replace(old, new, 1), encoding="utf-8")

    def assertFailsWith(self, needle):
        code, out = self.run_validator()
        self.assertEqual(code, 1, out)
        self.assertIn(needle, out)

    # --- the happy path --------------------------------------------------------------------

    def test_example_tree_passes(self):
        code, out = self.run_validator()
        self.assertEqual(code, 0, out)
        self.assertIn("OK: all frontmatter valid.", out)

    def test_single_topic_scope_passes(self):
        code, out = self.run_validator(self.root / "topics" / "anthropic-caching")
        self.assertEqual(code, 0, out)

    def test_insufficient_topic_may_have_no_sources(self):
        code, out = self.run_validator(self.root / "topics" / "openai-caching")
        self.assertEqual(code, 0, out)

    # --- score and enum grading ------------------------------------------------------------

    def test_enum_is_case_sensitive(self):
        self.edit(SRC_A, "answers_topic: full", "answers_topic: Full")
        self.assertFailsWith("field 'answers_topic' = 'Full' not in")

    def test_relevance_score_must_be_number(self):
        self.edit(SRC_A, "relevance_score: 0.92", "relevance_score: high")
        self.assertFailsWith("field 'relevance_score' should be a number")

    def test_missing_core_score_field(self):
        self.edit(SRC_A, "relevance_score: 0.92\n", "")
        self.assertFailsWith("missing required field 'relevance_score'")

    def test_list_field_must_be_a_list(self):
        self.edit(SRC_A, 'keywords: ["cache_control", "cache read price", "ttl"]',
                  "keywords: cache_control, ttl")
        self.assertFailsWith("field 'keywords' should be a YAML list")

    def test_empty_sources_fail_unless_insufficient(self):
        self.edit("topics/openai-caching/summary.md", "status: insufficient", "status: partial")
        self.assertFailsWith("no filed sources under sources/")

    # --- traceability ----------------------------------------------------------------------

    def test_filename_date_must_match_retrieved(self):
        self.edit(SRC_A, "retrieved: 2026-12-06", "retrieved: 2026-12-05")
        self.assertFailsWith("does not match retrieved=2026-12-05")

    def test_topic_field_must_match_folder(self):
        self.edit(SRC_A, 'topic: "anthropic-caching"', 'topic: "openai-caching"')
        self.assertFailsWith("does not match parent folder 'anthropic-caching'")

    def test_source_must_link_its_own_url(self):
        self.edit(SRC_A, "[Prompt caching (vendor docs)](https://example.com/anthropic/prompt-caching)",
                  "https://example.com/anthropic/prompt-caching")
        self.assertFailsWith("body has no markdown link")

    def test_broken_citation_link(self):
        self.edit("topics/anthropic-caching/summary.md",
                  "sources/20261206-vendor-caching-docs.md", "sources/20261206-does-not-exist.md")
        self.assertFailsWith("broken relative link")

    # --- strict YAML -----------------------------------------------------------------------

    def test_windows_path_in_double_quotes_is_rejected(self):
        self.edit(SRC_A, 'site: "example.com"', 'site: "C:\\new\\docs"')
        self.assertFailsWith("invalid YAML escape")


if __name__ == "__main__":
    unittest.main()
