import unittest
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "stage-on-pr.yml"


class TestStageOnPr(unittest.TestCase):
    def test_triggers_on_ready_pr_events_and_never_runs_pr_code(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("pull_request_target:", text)
        for action in ("opened", "reopened", "synchronize", "ready_for_review", "unlabeled"):
            self.assertIn(action, text)
        self.assertIn("!github.event.pull_request.draft", text)
        self.assertIn("github.event.pull_request.base.ref == 'main'", text)
        self.assertIn("do-not-stage", text)
        self.assertIn("release-rejected", text)
        self.assertIn("cancel-in-progress: true", text)
        self.assertIn("sleep 120", text)
        self.assertIn("actions/workflows/stage.yml/dispatches", text)
        self.assertIn("-f ref=main", text)
        self.assertNotIn("actions/checkout", text)


if __name__ == "__main__":
    unittest.main()
