"""Unit tests for token-quota optimizations in scripts/workflows/fix_and_stage_workflow.py."""

import ast
import unittest
from pathlib import Path

WORKFLOW_PATH = Path(__file__).resolve().parents[1] / "scripts" / "workflows" / "fix_and_stage_workflow.py"


def _load_workflow_helpers():
    """Compile and execute only the pure imports, constants, and function defs in the workflow."""
    source = WORKFLOW_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(WORKFLOW_PATH))
    helper_nodes = []
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom, ast.FunctionDef)):
            helper_nodes.append(node)
        elif isinstance(node, ast.Assign):
            targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
            if targets and all(name.isupper() for name in targets):
                helper_nodes.append(node)
    mod = ast.Module(body=helper_nodes, type_ignores=[])
    ns = {}
    exec(compile(mod, str(WORKFLOW_PATH), "exec"), ns)
    return ns


class TestFixAndStageWorkflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = WORKFLOW_PATH.read_text(encoding="utf-8")
        cls.ns = _load_workflow_helpers()

    def test_workflow_compiles_with_top_level_await_and_no_local_imports(self):
        compile(self.source, str(WORKFLOW_PATH), "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
        tree = ast.parse(self.source)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                self.assertNotIn(node.module or "", ("scripts", "server"))
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertFalse(alias.name.startswith(("scripts", "server")))

    def test_workflow_enforces_budgets_and_tracks_tokens(self):
        self.assertIn("with_budget(", self.source)
        self.assertIn("except BudgetExceeded", self.source)
        self.assertIn("tokens_used(", self.source)
        self.assertIn("open_pr_via_pipeline(", self.source)

    def test_infer_risk(self):
        infer_risk = self.ns["infer_risk"]
        self.assertEqual(infer_risk({"title": "Fix dark mode button color"}), "low")
        self.assertEqual(infer_risk({"title": "Replace dull melody bank cards"}), "low")
        self.assertEqual(infer_risk({"title": "Fix OAuth admin session cookie"}), "high")
        self.assertEqual(infer_risk({"title": "Prevent SSE privacy leak in room"}), "high")
        self.assertEqual(infer_risk({"title": "Randomize turn order", "labels": ["security"]}), "high")
        self.assertEqual(infer_risk({"title": "Fix scoring tiebreaker in round 2"}), "medium")
        self.assertEqual(infer_risk({"title": "Fix CSS color", "risk": "high"}), "high")

    def test_select_fixer_model(self):
        select_model = self.ns["select_fixer_model"]
        self.assertEqual(select_model({"risk": "low"}), "flash")
        self.assertEqual(select_model({"risk": "medium"}), "flash")
        self.assertEqual(select_model({"risk": "high"}), "inherit")
        self.assertEqual(select_model({"risk": "low", "needsRework": True}), "inherit")
        self.assertEqual(select_model({"risk": "low", "fixPr": 42}), "inherit")
        self.assertEqual(select_model({"risk": "high"}, "flash"), "flash")
        self.assertEqual(select_model({"risk": "low"}, "pro"), "pro")

    def test_should_run_peer_review(self):
        should_review = self.ns["should_run_peer_review"]
        self.assertFalse(should_review({"risk": "low"}, skip_review_low_risk=True))
        self.assertTrue(should_review({"risk": "low"}, skip_review_low_risk=False))
        self.assertTrue(should_review({"risk": "low", "needsRework": True}, skip_review_low_risk=True))
        self.assertTrue(should_review({"risk": "low", "fixPr": 99}, skip_review_low_risk=True))
        self.assertTrue(should_review({"risk": "medium"}, skip_review_low_risk=True))
        self.assertTrue(should_review({"risk": "high"}, skip_review_low_risk=True))

    def test_ensure_pr_body(self):
        ensure_pr_body = self.ns["ensure_pr_body"]
        body = ensure_pr_body(123, "Keep room header readable in light theme.", "")
        self.assertIn("Fixes #123", body)
        self.assertIn("Keep room header readable", body)

        already = ensure_pr_body(123, "Updated room header light theme colors. Fixes #123", "")
        self.assertEqual(already.count("#123"), 1)

        short = ensure_pr_body(45, "short", "Fix duplicate clue validation on reset.")
        self.assertIn("Fix duplicate clue validation", short)
        self.assertIn("Fixes #45", short)

    def test_parse_opened_pr(self):
        parse_pr = self.ns["parse_opened_pr"]
        self.assertEqual(
            parse_pr("Opened PR #221: https://github.com/sivaedupuganti/chilling-with-chai/pull/221\n"),
            (221, "https://github.com/sivaedupuganti/chilling-with-chai/pull/221"),
        )
        self.assertEqual(parse_pr("something else"), (0, ""))

    def test_format_issue_brief_and_truncation(self):
        fmt = self.ns["format_issue_brief"]
        brief = fmt(
            {"number": 7, "title": "Fix header", "body": "Header turns dark in light mode."},
            [{"user": {"login": "alice"}, "body": "Also check mobile width."}],
            pr={"number": 88, "title": "Fix #7", "body": "Fixes #7"},
            pr_comments=[{"user": {"login": "bob"}, "body": "Please add a unit test."}],
        )
        self.assertIn("### Issue #7: Fix header", brief)
        self.assertIn("@alice: Also check mobile width.", brief)
        self.assertIn("#### Existing PR #88: Fix #7", brief)
        self.assertIn("@bob: Please add a unit test.", brief)

        truncated = fmt({"number": 7, "title": "Long", "body": "x" * 500}, [], max_chars=120)
        self.assertLessEqual(len(truncated), 120)
        self.assertIn("truncated", truncated)


if __name__ == "__main__":
    unittest.main()
